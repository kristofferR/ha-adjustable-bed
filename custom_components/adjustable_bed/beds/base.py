"""Base class for bed controllers.

This module provides the abstract base class that all bed controllers must implement.
Each bed type (Linak, Richmat, Keeson, etc.) extends this class with protocol-specific
command encoding and position reading.
"""

from __future__ import annotations

import asyncio
import logging
from abc import abstractmethod
from collections.abc import (
    AsyncGenerator,
    Awaitable,
    Callable,
    Collection,
    Coroutine,
    Generator,
    Mapping,
    Sequence,
)
from contextlib import AbstractContextManager, asynccontextmanager, contextmanager
from contextvars import ContextVar
from typing import TYPE_CHECKING, Any, Final

from bleak import BleakClient
from bleak.exc import BleakError

if TYPE_CHECKING:
    from homeassistant.exceptions import ServiceValidationError

    from ..command_scheduler import StreamMember
    from ..coordinator import AdjustableBedCoordinator
    from .richmat.key_names import KeyNames

from ..alarm import AlarmCapability, AlarmRequest
from ..alarm_table import (
    OneTimeAlarmRecord as OneTimeAlarmRecord,
)
from ..alarm_table import (
    WeeklyAlarmRecord as WeeklyAlarmRecord,
)
from ..bed_traits import BedTraits, DeviceKind
from ..codec import cheerssleep as cheerssleep_codec
from ..codec import relax_remote as relax_remote_codec
from ..command_scheduler import (
    PAIRED_CLEANUP_STOP,
    CommandOutcome,
    Delivery,
    command_frames_not_counted,
    current_command_context,
    delivered,
    note_release_failed,
    sequence_continues,
)
from ..controller_state import (
    StateKey,
    StateUpdate,
)
from ..errors import BedCommandTimedOutError, BedNotConnectedError, invalid
from ..execution import (
    HOLD_CEILING_MS,
    NO_EXECUTION_CAPABILITIES,
    ExecutionCapabilities,
    ExecutionProfile,
)
from ..position_estimate import notify_release_failed
from ..position_seek import PositionSeekPolicy
from ..state_keys import UNDER_BED_LIGHTS_ON
from .cancellation import settled, settled_within
from .entity_specs import (
    POSITION_UNIT_DEGREES,
    ControllerButtonSpec,
    ControllerHoldSpec,
    ControllerLightSpec,
    ControllerMediaPlayerSpec,
    ControllerNumberSpec,
    ControllerSelectSpec,
    ControllerStateBinarySensorSpec,
    ControllerStateSensorSpec,
    ControllerSwitchSpec,
    ControllerTemperatureSpec,
    MotorCommandCallable,
    MotorControlSpec,
    PositionNumberSpec,
    build_position_number_spec,
)
from .gatt_write import GattWriter
from .lifecycle import CapabilitySnapshotPolicy, ControllerSession

_LOGGER = logging.getLogger(__name__)

# Host-side bound for a state report a control needs on a fresh link.
LIGHT_REPORT_WAIT_SECONDS: Final = 2.0

# Host-side bounds for following a move the bed finishes on its own. None is a
# protocol value: the bed is only asked once its reports have stopped changing.
_FOLLOW_STEP_SECONDS = 0.25
_FOLLOW_QUIET_SECONDS = 2.0
_FOLLOW_REPLY_SECONDS = 1.0
_FOLLOW_ASKS = 2
_FOLLOW_BOUND_SECONDS = 90.0
# How long the next command waits for the answer to a release already under way.
RELEASE_ANSWER_SECONDS = 0.5

CONTROLLER_GESTURE_RELEASE: ContextVar[bool] = ContextVar("controller_gesture_release", default=False)
MOVEMENT_RELEASE: ContextVar[bool] = ContextVar("movement_release", default=False)


def only_releases() -> bool:
    """Whether nobody pressed this STOP: it lets a key go, or cleans up after a movement."""
    return (
        CONTROLLER_GESTURE_RELEASE.get()
        or MOVEMENT_RELEASE.get()
        or PAIRED_CLEANUP_STOP.get() is not None
    )


async def end_movement(stop: Callable[[], Awaitable[None]]) -> None:
    """End a movement with its motor's Stop method. Nobody pressed Stop, so it only lets go."""
    token = MOVEMENT_RELEASE.set(True)
    try:
        await stop()
    finally:
        MOVEMENT_RELEASE.reset(token)

# The standard motor layout: axis -> motor_count needed before it is exposed.
_STANDARD_POSITION_AXES: Final[tuple[tuple[str, int], ...]] = (
    ("back", 2),
    ("legs", 2),
    ("head", 3),
    ("feet", 4),
)


class BedController(GattWriter):
    """Abstract base class for bed controllers.

    Subclasses must implement:
    - control_characteristic_uuid: The BLE characteristic UUID for sending commands
    - Motor control methods (move_head_up, move_head_down, etc.)
    - Preset methods (preset_flat, preset_memory, program_memory)

    Methods with default implementations (override if needed):
    - write_command: Delegates to _write_gatt_with_retry (override for custom writes)
    - start_notify/stop_notify: No-op (override for position feedback)
    - read_positions: No-op (override for position reading)
    - _move_with_stop: Movement with guaranteed STOP (requires _send_stop)
    - _preset_with_stop: Preset with guaranteed STOP (requires _send_stop)

    Optional methods that can be overridden:
    - preset_zero_g, preset_anti_snore, preset_tv
    - lights_on, lights_off, lights_toggle
    - massage_* methods
    """

    _write_with_response: bool = True
    # For products identified from the receiver rather than a selectable variant.
    detected_device_kind: DeviceKind | None = None

    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        """Initialize the controller.

        Args:
            coordinator: The AdjustableBedCoordinator managing the BLE connection
        """
        self._coordinator = coordinator
        # The controller factory stamps the bed type's record here; see bed_traits.
        self.static_traits = BedTraits()
        self._notify_callback: Callable[[str, float], None] | None = None
        self._raw_notify_callback: Callable[[str, bytes], None] | None = None
        self._ble_lock = asyncio.Lock()
        self._command_side: ContextVar[str | None] = ContextVar(
            f"adjustable_bed_command_side_{id(self)}", default=None
        )

    @property
    def selected_command_target(self) -> str | None:
        """An app-local wire target that queued commands must capture at admission."""
        return None

    @property
    def requires_single_command_target(self) -> bool:
        """Reject commands selecting multiple physical receivers before admission."""
        return self.static_traits.single_command_target

    def command_start_allowed(self, resources: Collection[str]) -> bool:
        """Check app start gates before a request can preempt another command.

        STOP uses its separate admission path and never calls this hook.
        """
        return True

    @property
    def command_side(self) -> str | None:
        """Return the logical side bound to the current command task."""
        return self._command_side.get()

    @contextmanager
    def side_scope(self, side: str | None) -> Generator[None]:
        """Bind ``side`` to calls on this controller inside the block.

        Single-address paired beds share one controller and one BLE command
        lock. Each logical side scopes its calls instead of mutating the
        configured legacy variant. ``None`` leaves the current binding alone.
        """
        if side is None:
            yield
            return
        token = self._command_side.set(side)
        try:
            yield
        finally:
            self._command_side.reset(token)

    @property
    def ble_lock(self) -> asyncio.Lock:
        """Return the BLE operation lock.

        This lock should be acquired by any code that performs BLE read/write
        operations to prevent concurrent GATT operations which can cause
        'operation in progress' errors on some BLE backends.
        """
        return self._ble_lock

    def set_raw_notify_callback(self, callback: Callable[[str, bytes], None] | None) -> None:
        """Set a callback to receive raw notification data.

        This is used by diagnostics to capture raw BLE notifications without
        disrupting normal notification handling. The callback receives the
        characteristic UUID and raw bytes for each notification.

        Args:
            callback: Function to call with (characteristic_uuid, data), or None to clear.
        """
        self._raw_notify_callback = callback

    def forward_raw_notification(
        self, characteristic_uuid: str, data: bytes, *, log_payload: bool = True
    ) -> None:
        """Forward raw notification data to the registered callback.

        Subclasses should call this from their notification handlers to
        enable diagnostics capture.

        Args:
            characteristic_uuid: The UUID of the characteristic that sent the notification.
            data: The raw notification data bytes.
            log_payload: Include bytes in debug logs. Private channels log only their length.
        """
        if cheerssleep_codec.matches_characteristic(characteristic_uuid, "3589"):
            # Several apps share this channel, so a bed can report a sleeper's rates
            # whichever app it is set up with.
            log_payload = log_payload and not (
                cheerssleep_codec.private_notification(data)
                or relax_remote_codec.private_notification(data)
            )
        _LOGGER.debug(
            "GATT notify from %s (%s): %s",
            self._coordinator.address,
            characteristic_uuid,
            data.hex() if log_payload else f"{len(data)} bytes",
        )
        if self._raw_notify_callback is not None:
            try:
                self._raw_notify_callback(characteristic_uuid, data)
            except Exception:
                _LOGGER.debug("Error in raw notification callback", exc_info=True)

    def forward_controller_state_update[T](self, key: StateKey[T], value: T) -> None:
        """Forward non-position controller state to the coordinator."""
        self._coordinator.handle_controller_state_update(key, value)

    def forward_controller_state_updates(self, *updates: StateUpdate) -> None:
        """Forward several ``KEY(value)`` updates at once."""
        self._coordinator.handle_controller_state_updates(*updates)

    def sent_state(
        self, *updates: StateUpdate, is_current: Callable[[], bool] | None = None
    ) -> AbstractContextManager[None]:
        """Publish values the step inside sets but the bed does not report.

        Wrap the write: ``with self.sent_state(KEY(value)): await self.write(...)``.
        Only as far as it reached the bed: nothing sent publishes nothing, a
        step cut off between frames makes the values unknown. Settled also when
        the step raises, which still propagates. A session-bound writer can
        suppress publication once its owner changes.
        """

        def show(delivery: Delivery) -> None:
            if not updates or is_current is not None and not is_current():
                return
            if delivery is Delivery.SENT:
                self.forward_controller_state_updates(*updates)
            elif delivery is Delivery.PARTIAL:
                self.forward_controller_state_updates(
                    *(StateUpdate(update.key, None) for update in updates)
                )

        return delivered(show)

    @property
    def client(self) -> BleakClient | None:
        """Return the BLE client."""
        return self._coordinator.client

    @property
    def supports_single_address_pairing(self) -> bool:
        """Whether this profile supports a one-address side selector."""
        return True

    @property
    def commands_share_timer(self) -> bool:
        """Whether every command replaces one physical stream, across axes and sides."""
        return False

    @property
    def sides_share_motor_timer(self) -> bool:
        """Whether a motor key on one side replaces motion on the other side of a one-address pair.

        Unlike ``commands_share_timer``, light, massage and other keys leave that motion alone.
        """
        return False

    @property
    def side_stop_ends_other_hold(self) -> bool:
        """Whether one side's STOP ends a hold on the other side of a one-address pair.

        Otherwise that STOP waits for the hold, up to its ceiling.
        """
        return False

    @property
    def reconnect_for_explicit_stop(self) -> bool:
        """Whether a released paired side must reconnect for a user-requested STOP."""
        return False

    @property
    def stop_on_active_sequential_link(self) -> bool:
        """Whether a side-wide cover STOP must settle before its active pair link closes."""
        return False

    @property
    def sequential_stop_on_current_link(self) -> bool:
        """Whether an active sequential side uses one neutral release for both STOP routes."""
        return False

    @property
    def paired_cleanup_stop(self) -> Callable[[], Awaitable[None]] | None:
        """Motor-only cleanup to run on the current link after a paired failure."""
        return None

    @property
    def stop_session_token(self) -> object | None:
        """Identity of a STOP session that can change while its client stays connected."""
        return None

    @property
    def paired_abort_requires_registered_stop(self) -> bool:
        """Whether paired failure releases only through the admitted command's hook."""
        return False

    @property
    def execution(self) -> ExecutionCapabilities:
        """Return the held and concurrent execution this controller may use.

        Family controllers take their app profile's declaration through
        ``ProfileExecution``; standalone controllers override this property.
        Anything else keeps the empty default: finite pulses, serialized motors.
        """
        return NO_EXECUTION_CAPABILITIES

    # Merged stream (#516). A controller that declares ``execution.concurrent``
    # composes its live members; the others never receive these calls.
    @property
    def stream_tick_s(self) -> float:
        """Refresh interval of a merged stream's composed frames."""
        raise NotImplementedError("This controller does not compose concurrent motors")

    @property
    def stream_press_ms(self) -> int | None:
        """How long a cover press moves its motor as a stream member.

        ``None`` runs the press as its own serial command, behind any other motor.
        """
        return None

    @property
    def stream_deadline(self) -> float | None:
        """Absolute expiry when the profile limits the whole merged stream."""
        return None

    @asynccontextmanager
    async def stream_session(self) -> AsyncGenerator[None]:
        """Prepare the live link before the first merged motion is timed."""
        yield

    async def write_stream_tick(self, members: tuple[StreamMember, ...]) -> None:
        """Write one composed refresh carrying every live member."""
        raise NotImplementedError("This controller does not compose concurrent motors")

    async def end_stream_member(
        self, member: StreamMember, remaining: tuple[StreamMember, ...]
    ) -> None:
        """Run one ending member's own cleanup while ``remaining`` keep moving."""
        raise NotImplementedError("This controller does not compose concurrent motors")

    async def release_stream(self) -> None:
        """Run the profile release after the last stream member ended."""
        raise NotImplementedError("This controller does not compose concurrent motors")

    def leased_hold_refreshes(self, repeat_ms: int) -> int | None:
        """Refreshes of an open-ended leased hold at the app's own interval (#483).

        ``None`` unless the running command carries a hold lease and this
        controller declares a streamed hold; callers then keep their finite
        pulses. Within a lease the count spans the hold ceiling at
        ``repeat_ms``. The lease ends the loop first, through its cancel event.
        """
        context = current_command_context()
        if (
            context is None
            or context.lease is None
            or context.cancel_event is not self._coordinator.cancel_command
            or self.execution.hold != "stream"
        ):
            return None
        return HOLD_CEILING_MS // repeat_ms + 1

    def leased_hold_ms(self, press_ms: int) -> int:
        """How long one press holds: ``press_ms``, or the hold ceiling under a lease (#483).

        A controller whose press is a fixed-length held control uses this so a
        renewable hold runs until its lease ends, through its cancel event.
        Outside a lease, or without a declared hold, the press keeps its length.
        """
        context = current_command_context()
        if (
            context is None
            or context.lease is None
            or context.cancel_event is not self._coordinator.cancel_command
            or (ceiling := self.execution.hold_ceiling_ms) is None
        ):
            return press_ms
        return ceiling

    @property
    def newly_enabled_entities(self) -> frozenset[tuple[str, str]]:
        """(domain, key) of entities earlier releases created disabled by default.

        Startup enables their integration-disabled rows now that this bed enables
        them by default; a row the user disabled stays disabled.
        """
        return frozenset()

    @property
    def buttons_off_by_default(self) -> frozenset[str]:
        """Keys of shared buttons a new owner of this bed gets disabled.

        For a button that does nothing on this model but shipped in a release.
        Owners who already have it keep it as it is.
        """
        return frozenset()

    @property
    def auto_stops_on_idle(self) -> bool:
        """Return True if motors auto-stop when commands stop arriving.

        Controllers whose protocol defines no STOP/release frame can override
        this to skip an invented cleanup write.
        """
        return False

    @property
    def requires_persistent_connection(self) -> bool:
        """Return True if the BLE link must be held open for the entry's lifetime.

        Defaults to the bed type's ``persistent_connection`` trait (e.g. Leggett &
        Platt Gen2 / LP Comfort Connect pending bonded-reconnect hardware
        confirmation), so the coordinator never idle-disconnects them. Controllers
        override this only to refine it at runtime. Because this is a property of
        the resolved controller, it is authoritative even when the bed
        type/variant resolves to different protocols at connect time.
        """
        return self.static_traits.persistent_connection

    @property
    def requires_connection_reset(self) -> bool:
        """Discard an unusable BLE session before the next ordinary operation.

        STOP and in-flight cleanup still use their captured connection.
        """
        return False

    @property
    def uses_ble_connection(self) -> bool:
        """Whether connection controls and a BLE connection sensor make sense."""
        return True

    @property
    def requires_disconnected_transport(self) -> bool:
        """Return True when the selected operation uses a non-central role.

        Some protocol roles use a local host transport whose session must stay
        disconnected from the bed's central GATT server. Controllers opt into
        that role only while it is selected, and the coordinator fails closed
        unless ``disconnected_transport_ready`` is also true.
        """
        return False

    @property
    def disconnected_transport_ready(self) -> bool:
        """Return whether the selected non-central transport can accept commands."""
        return False

    @property
    def holds_link_after_stalled_reconnect(self) -> bool:
        """Return True to hold the link once a connect has stalled this session.

        For receivers that keep advertising but often refuse or time out
        reconnects. Until a connect times out or aborts, the configured handoff
        applies, so receivers that reconnect normally stay free for their apps.
        """
        return False

    @property
    def manual_disconnect_strands_connection(self) -> bool:
        """Return True if a manual disconnect would leave the bed unrecoverable.

        Distinct from ``requires_persistent_connection``: persistent beds that can
        still reconnect on demand (e.g. Sleep Number MCR) keep the Disconnect
        control as a way to release the single BLE connection. Beds that can only
        reconnect in pairing mode (LP Comfort Connect) override this to True so the
        Disconnect button is hidden — pressing it would strand the integration.
        """
        return False

    @property
    def position_seek_policy(self) -> PositionSeekPolicy:
        """Return the protocol movement policy for feedback-driven seeking.

        Controller families with protocol evidence for other seek tuning or
        behavior (coast compensation, endpoint completion, held-command steps)
        override this to return a policy subclass.
        """
        return PositionSeekPolicy(self)

    @property
    def passive_position_reconciliation_interval(self) -> float | None:
        """Return the idle interval for passive position reconciliation reads.

        Return None to disable background reconciliation. Controllers that do
        not receive reliable updates from external remotes can override this to
        request low-frequency readbacks while idle so Home Assistant eventually
        catches up with out-of-band movement.
        """
        return None

    @property
    def diagnostic_poll_interval(self) -> float | None:
        """Optional diagnostic refresh cadence on an already live connection.

        Polls are preemptible, never connect or extend the idle deadline, and
        remain disabled unless the controller explicitly requests them.
        """
        return None

    async def async_refresh_diagnostics(self) -> None:
        """Refresh controller-declared diagnostics under the coordinator's query lock."""
        return None

    @property
    def diagnostic_advertisement_interval(self) -> float | None:
        """Optional HA advertisement sampling on a live link, with no GATT traffic."""
        return None

    def update_advertisement_diagnostics(
        self, rssi: int | None, source: str | None, seen_at: float | None
    ) -> None:
        """Publish explicitly sourced host observations, never remote-read equivalence."""
        return None

    def invalidate_diagnostics(self) -> None:
        """Clear observed diagnostic state when its BLE session ends."""
        return None

    def log_discovered_services(self, level: int = logging.DEBUG) -> None:
        """Log all discovered GATT services and characteristics.

        Useful for debugging when expected services/characteristics are not found.
        Call this method when the controller fails to find the expected BLE
        services to help users report issues with new device variants.

        Args:
            level: Logging level (default: DEBUG). Use logging.INFO for
                   more visibility when debugging connection issues.
        """
        client = self.client
        if client is None or client.services is None:
            _LOGGER.log(level, "No BLE services discovered (client not connected)")
            return

        services_count = len(list(client.services))
        _LOGGER.log(
            level,
            "Discovered %d GATT services on %s:",
            services_count,
            self._coordinator.address,
        )

        for service in client.services:
            _LOGGER.log(
                level,
                "  Service: %s",
                service.uuid,
            )
            for char in service.characteristics:
                props = ", ".join(char.properties)
                _LOGGER.log(
                    level,
                    "    Char: %s [%s]",
                    char.uuid,
                    props,
                )

    @property
    def diagnostic_read_exclusions(self) -> frozenset[str]:
        """Lowercase UUIDs whose live reads belong exclusively to this controller.

        Support captures retain their GATT metadata and controller-received
        data without issuing a competing read on the shared connection.
        """
        return frozenset()

    @property
    @abstractmethod
    def control_characteristic_uuid(self) -> str:
        """Return the UUID of the control characteristic.

        This is the BLE characteristic that accepts motor/preset commands.
        """

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        """Write a command to the bed.

        Default implementation delegates to _write_gatt_with_retry() using
        the control_characteristic_uuid and configured GATT response mode.
        Subclasses with custom write behavior (init sequences, handle-based
        writes, custom error handling) should override this method.

        Args:
            command: The command bytes to send (protocol-specific format)
            repeat_count: Number of times to repeat the command. Motor movements
                         typically need 10-25 repeats to keep the motor running.
            repeat_delay_ms: Delay between repeats in milliseconds
            cancel_event: Optional event that signals cancellation (e.g., user
                         pressed stop). If not provided, uses the coordinator's
                         cancel event.

        Raises:
            ConnectionError: If not connected to the bed
            BleakError: If the GATT write fails
        """
        await self._write_gatt_with_retry(
            self.control_characteristic_uuid,
            command,
            repeat_count=repeat_count,
            repeat_delay_ms=repeat_delay_ms,
            cancel_event=cancel_event,
            response=self._write_with_response,
        )

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        """Start listening for position notifications.

        Default implementation stores the callback without subscribing to
        BLE notifications. Subclasses with position feedback should override
        this to subscribe to the appropriate characteristics.

        Args:
            callback: Function called with (position_name, angle) when position
                     updates are received. position_name is one of: "back",
                     "legs", "head", "feet". angle is in degrees (0.0 = flat).
                     May be None for beds that require notification setup for
                     protocol reasons (e.g., Jensen PIN unlock) even when
                     position feedback is not needed.
        """
        self._notify_callback = callback

    async def async_discover_capabilities(self) -> None:
        """Resolve connect-time capabilities before entity platforms are loaded."""

    def capability_snapshot(self) -> dict[str, Any] | None:
        """Return discovered capabilities safe to persist across connections."""
        return None

    def on_disconnect(self) -> None:
        """Invalidate connection-owned work immediately when the BLE link drops."""

    async def stop_notify(self) -> None:
        """Stop listening for position notifications.

        Default implementation clears the callback. Subclasses with active
        BLE subscriptions should override to unsubscribe.
        """
        self._notify_callback = None

    async def read_positions(self, motor_count: int = 2) -> None:
        """Read current position data from all motor position characteristics.

        Default implementation is a no-op for beds without position feedback.
        Subclasses with position reading should override this.

        Args:
            motor_count: Number of motors to read positions for (2-4)
        """

    async def _send_stop(self) -> None:
        """Send a STOP command with a fresh cancel event.

        Subclasses should override this to send their protocol-specific stop
        command. Used by _move_with_stop() and _preset_with_stop().

        Raises:
            NotImplementedError: If the subclass hasn't implemented this
        """
        raise NotImplementedError("Subclass must implement _send_stop or override _move_with_stop")

    def motor_pulse_settings(self) -> tuple[int, int]:
        """Return the effective repeat count and delay for motor movement."""
        return (
            self._coordinator.motor_pulse_count,
            self._coordinator.motor_pulse_delay_ms,
        )

    def validate_timed_movement(self, motor: str, direction: str, duration_ms: int) -> None:
        """Validate controller-specific timed limits before any target moves."""

    def timed_movement_requires_live(self, motor: str, direction: str) -> bool:
        """Whether a timed move must validate this motor on the writing link."""
        return self.motor_press_requires_live(motor, direction) or self.command_capabilities_require_live("motor")

    def pending_motor_resource(self, motor: str) -> str | None:
        """Resource to reserve for a motor whose presence needs a live check."""
        return None

    def motor_press_requires_live(self, motor: str, direction: str) -> bool:
        """Whether a Both press needs every receiver checked before either moves."""
        return self.pending_motor_resource(motor) is not None or self.command_capabilities_require_live(
            "motor_press"
        )

    @property
    def timed_move_owns_release(self) -> bool:
        """Whether the motor command releases on its own original link."""
        return False

    def command_capabilities_require_live(self, action: str) -> bool:
        """Whether this action depends on capabilities checked on its writing link."""
        return False

    def memory_slot_requires_live(self, slot: int, *, saving: bool) -> bool:
        """Whether this slot may change across connections."""
        return self.command_capabilities_require_live("memory") is True or (
            saving and self.command_capabilities_require_live("memory_save") is True
        )

    def validate_live_motor(self) -> None:
        """Check receiver-specific start gates on the writing link."""

    @property
    def command_capability_session(self) -> object | None:
        """Identity of the live session used to validate a command."""
        client = self.client
        return client if client is not None and client.is_connected else None

    def timed_move_repeat_count(self, duration_ms: int, pulse_delay_ms: int) -> int:
        """Plan repeats including the immediate first write."""
        return max(2, (duration_ms + pulse_delay_ms - 1) // pulse_delay_ms + 1)

    def not_supported(self, feature: str) -> ServiceValidationError:
        """The error for a request this bed cannot carry out, such as "memory preset 3"."""
        return invalid("feature_not_supported", device_name=self._coordinator.name, feature=feature)

    @asynccontextmanager
    async def releasing(
        self, release: Callable[[], Coroutine[Any, Any, object]]
    ) -> AsyncGenerator[None]:
        """Run the movement in the block, then always ``release`` it.

        A failed release raises, unless the movement already failed: its own
        error then wins and the release failure is logged. A cancelled movement
        stays cancelled, and the coordinator reports the release failure. Either
        way the position estimate stops trusting the movement. The release
        finishes even when the caller is cancelled again meanwhile.
        """
        try:
            yield
        except BaseException:
            try:
                await settled(release())
            except Exception as err:
                notify_release_failed(self._coordinator)
                note_release_failed(err)
                _LOGGER.warning("Could not stop the bed after a failed movement", exc_info=True)
            raise
        try:
            await settled(release())
        except Exception:
            notify_release_failed(self._coordinator)
            raise

    async def _settle_release(self, release: Coroutine[Any, Any, object]) -> None:
        """Finish a ``release`` that the caller's cancellation meets under way.

        For a hold that ends itself on the cancel event: the coordinator's own
        cancellation comes a moment later. A bed that never answers holds STOP or
        the next command back for half a second at most. A release that fails or
        stays unanswered is reported, and the cancellation still ends the hold.
        """
        failure: Exception | None = BedCommandTimedOutError()

        async def run() -> None:
            nonlocal failure
            try:
                await release
                failure = None
            except Exception as err:  # noqa: BLE001 - raised or reported below
                failure = err

        try:
            await settled_within(run(), RELEASE_ANSWER_SECONDS)
        except asyncio.CancelledError:
            if failure is not None:
                notify_release_failed(self._coordinator)
                note_release_failed(failure)
            raise
        if failure is not None:
            raise failure

    def _hold_interrupted(self) -> asyncio.Event:
        """Return the event that ends the app's pause before a release.

        It is set when Stop, a new command or a let-go button ends the hold. A lease
        that runs out also sets the cancel event, but keeps the pause.
        """
        cancel = self._coordinator.cancel_command
        context = current_command_context()
        if (
            context is not None
            and context.cancel_event is cancel
            and context.cancel_reason in (CommandOutcome.RELEASED, CommandOutcome.EXPIRED)
        ):
            return context.cancel_event_after(context.cancel_generation)
        return cancel

    async def _move_with_stop(self, command: bytes) -> None:
        """Execute a movement command with guaranteed STOP at end.

        Uses coordinator's motor_pulse_count and motor_pulse_delay_ms for timing.
        Subclasses that need different movement patterns should override this.
        Requires _send_stop() to be implemented.

        Args:
            command: The movement command bytes to send repeatedly.
        """
        try:
            pulse_count, pulse_delay = self.motor_pulse_settings()
            await self.write_command(command, repeat_count=pulse_count, repeat_delay_ms=pulse_delay)
        finally:
            await self._send_stop()

    async def _preset_with_stop(
        self, command: bytes, repeat_count: int = 100, repeat_delay_ms: int = 300
    ) -> None:
        """Execute a preset command with guaranteed STOP at end.

        Subclasses that need different preset patterns should override this.
        Requires _send_stop() to be implemented.

        Args:
            command: The preset command bytes to send.
            repeat_count: Number of times to repeat (default 100).
            repeat_delay_ms: Delay between repeats in ms (default 300).
        """
        try:
            await self.write_command(
                command, repeat_count=repeat_count, repeat_delay_ms=repeat_delay_ms
            )
        finally:
            await self._send_stop()

    def _follows_moves(self) -> bool:
        """Whether the bed reports where a move it finishes on its own has got to."""
        return not self._coordinator.disable_angle_sensing and self.supports_position_feedback

    def _move_feedback(self) -> object:
        """What a move in progress keeps changing; compared to see the bed settle."""
        return dict(self._coordinator.position_data)

    async def _ask_move_feedback(self) -> None:
        """Ask the bed for what ``_move_feedback`` compares."""
        await self.read_positions(self._coordinator.motor_count)

    async def follow_autonomous_move(self) -> None:
        """Keep the command, and so the link, until the bed has stopped moving.

        For a preset, memory recall or target the bed finishes on its own after
        the frames are sent. Position reports the bed pushes are only listened
        to. Once they have been unchanged for a while the bed is asked, and a
        report that changes nothing ends the move; a bed that does not answer
        is asked once more. Stop, a newer command and a lost link end it at
        once; Stop itself is the coordinator's to send. A command that is not
        the last of its sequence does not wait, so the rest is not held back.
        """
        coordinator = self._coordinator
        if not self._follows_moves() or sequence_continues():
            return
        cancel_event = coordinator.cancel_command
        loop = asyncio.get_running_loop()
        bound = loop.time() + _FOLLOW_BOUND_SECONDS
        reports = 0

        def reported(_positions: dict[str, float]) -> None:
            nonlocal reports
            reports += 1

        def ended() -> bool:
            return (
                cancel_event.is_set()
                or coordinator.command_scheduler.has_pending
                or not coordinator.is_connected
                or loop.time() >= bound
            )

        stop_counting = coordinator.register_position_callback(reported)
        try:
            seen = self._move_feedback()
            quiet_until = loop.time() + _FOLLOW_QUIET_SECONDS
            asks = reports_when_asked = 0
            while not ended():
                current = self._move_feedback()
                if current != seen:
                    seen, asks = current, 0
                    quiet_until = loop.time() + _FOLLOW_QUIET_SECONDS
                elif loop.time() >= quiet_until:
                    if asks and (reports != reports_when_asked or asks == _FOLLOW_ASKS):
                        return
                    asks, reports_when_asked = asks + 1, reports
                    # A read that stalls must not hold back Stop or a queued command.
                    # Started at once, so nothing can be queued between the check and the read.
                    read = asyncio.create_task(self._ask_move_feedback(), eager_start=True)
                    stop = asyncio.ensure_future(cancel_event.wait())
                    try:
                        while not read.done():
                            await asyncio.wait(
                                (read, stop),
                                timeout=_FOLLOW_STEP_SECONDS,
                                return_when=asyncio.FIRST_COMPLETED,
                            )
                            if not read.done() and ended():
                                return
                        read.result()
                    except (BleakError, ConnectionError, TimeoutError) as err:
                        _LOGGER.debug("Position read after a move failed: %s", err)
                        return
                    finally:
                        read.cancel()
                        stop.cancel()
                        await asyncio.gather(read, stop, return_exceptions=True)
                    quiet_until = loop.time() + _FOLLOW_REPLY_SECONDS
                try:
                    await asyncio.wait_for(cancel_event.wait(), _FOLLOW_STEP_SECONDS)
                except TimeoutError:
                    pass
        finally:
            stop_counting()

    async def read_non_notifying_positions(self) -> None:
        """Read positions only for motors that don't support notifications.

        Used for efficient polling during movement - only reads motors that
        don't push updates via BLE notifications.

        Default implementation does nothing. Override in subclasses where
        some motors support notifications and others don't.
        """

    async def prepare_for_position_read(self) -> None:
        """Do controller-specific setup before an initial or passive position read."""

    async def prepare_for_movement(self) -> None:
        """Complete controller setup before an externally timed movement starts."""

    # Direct position control (optional)
    # Beds that can command motors to specific positions should override these

    @property
    def supports_direct_position_control(self) -> bool:
        """Return True if the bed supports setting motor positions directly.

        Beds that can command motors to specific positions (0-100%) should
        override this to return True and implement set_motor_position().
        This allows the coordinator to skip the incremental seek loop.
        """
        return False

    def can_skip_direct_position(self, motor: str) -> bool:
        """Whether a matching position report lets a seek skip the direct command."""
        return True

    @property
    def position_validation_requires_connection(self) -> bool:
        """Whether service preflight needs live state rather than a capability snapshot."""
        return False

    def validate_position_request(self, motor: str, position: float) -> None:
        """Reject live protocol constraints before any service target starts moving."""
        return None

    def standalone_seek_sides(self) -> tuple[str, ...] | None:
        """Return sides to seek independently when standalone selection covers both sides."""
        return None

    async def async_read_confirmed_position(self, position_key: str) -> float | None:
        """Query ``position_key`` and return only a confirmed post-submit reading."""
        del position_key
        return None

    def angle_to_native_position(self, motor: str, angle: float) -> int:
        """Convert an angle value to the bed's native position format.

        Override in subclasses that use a different position format.
        Default implementation assumes angle IS the position (for percentage beds).

        Args:
            motor: Motor name ("head", "back", "legs", "feet")
            angle: Angle in degrees (or percentage for some bed types)

        Returns:
            Position in the bed's native format (typically 0-100)
        """
        return int(angle)

    @property
    def supports_combined_position_control(self) -> bool:
        """Whether requested axes must be composed into one direct target frame."""
        return False

    async def set_motor_positions(self, positions: Mapping[str, int]) -> None:
        """Set a validated group of native axis targets in one command."""
        raise NotImplementedError("Combined position control is not supported")

    async def set_motor_position(self, motor: str, position: int) -> None:
        """Set a motor to a specific position (0-100).

        Override in subclasses that support direct position control.

        Args:
            motor: Motor name ("head", "back", "legs", "feet")
            position: Target position as percentage (0=flat, 100=max)

        Raises:
            NotImplementedError: If the bed doesn't support direct position control
        """
        raise NotImplementedError(
            f"{self.__class__.__name__} does not support direct position control"
        )

    # Motor control methods
    # These move motors for a fixed duration (~1-2 seconds) then auto-stop.
    # Implementations should use try/finally to ensure stop is always sent.

    @abstractmethod
    async def move_head_up(self) -> None:
        """Move head motor up for a short duration, then stop."""

    @abstractmethod
    async def move_head_down(self) -> None:
        """Move head motor down for a short duration, then stop."""

    @abstractmethod
    async def move_head_stop(self) -> None:
        """Immediately stop head motor movement."""

    @abstractmethod
    async def move_back_up(self) -> None:
        """Move back motor up for a short duration, then stop.

        Note: Some beds treat back and head as the same motor.
        """

    @abstractmethod
    async def move_back_down(self) -> None:
        """Move back motor down for a short duration, then stop."""

    @abstractmethod
    async def move_back_stop(self) -> None:
        """Immediately stop back motor movement."""

    @abstractmethod
    async def move_legs_up(self) -> None:
        """Move legs motor up for a short duration, then stop.

        Note: Some beds treat legs and feet as the same motor.
        """

    @abstractmethod
    async def move_legs_down(self) -> None:
        """Move legs motor down for a short duration, then stop."""

    @abstractmethod
    async def move_legs_stop(self) -> None:
        """Immediately stop legs motor movement."""

    @abstractmethod
    async def move_feet_up(self) -> None:
        """Move feet motor up for a short duration, then stop."""

    @abstractmethod
    async def move_feet_down(self) -> None:
        """Move feet motor down for a short duration, then stop."""

    @abstractmethod
    async def move_feet_stop(self) -> None:
        """Immediately stop feet motor movement."""

    @abstractmethod
    async def stop_all(self) -> None:
        """Immediately stop all motor movement."""

    # Preset methods

    @abstractmethod
    async def preset_flat(self) -> None:
        """Move bed to flat (zero) position.

        This command runs until the bed reaches flat position, which may
        take 30+ seconds depending on current position.
        """

    @abstractmethod
    async def preset_memory(self, memory_num: int) -> None:
        """Move bed to a saved memory preset position.

        Args:
            memory_num: Memory slot number (1-4, availability varies by bed)
        """

    async def recall_memory(self, slot: int, *, hold_ms: int) -> None:
        """Recall a local memory with an explicit caller-owned hold policy."""
        raise NotImplementedError("Held local memories are unavailable")

    @property
    def supports_held_memory_recall(self) -> bool:
        """Whether ``goto_preset`` may choose the recall hold duration."""
        return type(self).recall_memory is not BedController.recall_memory

    def supports_memory_recall_duration(self, slot: int) -> bool:
        """Whether the selected memory slot can use an explicit hold duration."""
        return self.supports_held_memory_recall

    @abstractmethod
    async def program_memory(self, memory_num: int) -> None:
        """Save the current bed position to a memory preset.

        Args:
            memory_num: Memory slot number to save to (1-4)

        Note:
            Not all beds support programming memory presets. Check the
            specific controller implementation for support.
        """

    @property
    def memory_programming_requires_confirmation(self) -> bool:
        """Return True when saving requires an explicit acknowledgement."""
        return False

    @property
    def memory_confirmation_target(self) -> str | None:
        """Live selector a confirmed overwrite depends on, if not pinned at admission."""
        return None

    async def prepare_memory_programming(self, memory_num: int) -> Callable[[], None] | None:
        """Get any live slot prerequisite the shared save action must retain."""
        return None

    async def program_memory_confirmed(self, memory_num: int) -> None:
        """Save a memory after confirmation was checked by the caller."""
        await self.program_memory(memory_num)

    # Capability properties - override in subclasses that support these features
    # These are used by button.py and cover.py to determine which entities to create

    @property
    def supports_preset_flat(self) -> bool:
        """Return True if bed has a dedicated flat preset.

        Some beds (like Linak) don't have a native flat command - they use
        Memory 1 which may not actually be programmed as flat. Those controllers
        should override this to return False.
        """
        return True

    @property
    def supports_preset_zero_g(self) -> bool:
        """Return True if bed supports zero gravity preset."""
        return False

    @property
    def supports_preset_anti_snore(self) -> bool:
        """Return True if bed supports anti-snore preset."""
        return False

    @property
    def supports_preset_tv(self) -> bool:
        """Return True if bed supports TV preset."""
        return False

    @property
    def supports_preset_lounge(self) -> bool:
        """Return True if bed supports lounge preset."""
        return False

    @property
    def supports_preset_reading(self) -> bool:
        """Return True if bed supports a Reading preset."""
        return False

    @property
    def supports_preset_swing(self) -> bool:
        """Return True if bed supports a physical swing/rocking mode."""
        return False

    @property
    def supports_preset_incline(self) -> bool:
        """Return True if bed supports incline preset."""
        return False

    @property
    def supports_preset_both_up(self) -> bool:
        """Return True if bed supports moving both head and legs up simultaneously."""
        return False

    @property
    def supports_relaxing_bedtime(self) -> bool:
        """Return True if the bed exposes a relaxing-bedtime preset."""
        return False

    @property
    def supports_memory_presets(self) -> bool:
        """Return True if bed supports recalling saved memory presets."""
        return False

    @property
    def supports_lights(self) -> bool:
        """Return True if bed has controllable lighting."""
        return False

    @property
    def supports_light(self) -> bool:
        """Backward-compatible alias for supports_lights."""
        return self.supports_lights

    @property
    def uses_legacy_light_switch(self) -> bool:
        """Keep a previously shipped on/off light's switch registry identity."""
        return False

    @property
    def supports_under_bed_lights(self) -> bool:
        """Return True if bed supports dedicated under-bed light commands."""
        return False

    @property
    def supports_bed_presence(self) -> bool:
        """Return True if bed supports occupancy/bed-presence queries."""
        return False

    @property
    def bed_presence_sides(self) -> tuple[str, ...]:
        """Return the bed sides that report occupancy, e.g. ``("left", "right")``.

        Empty for single-sleeper beds and for controllers without presence
        reporting. Only meaningful when ``supports_bed_presence`` is True.
        """
        return ()

    @property
    def thermal_climate_sides(self) -> tuple[str, ...]:
        """Return the bed sides exposing heating/cooling climate control.

        Empty when the bed has no thermal climate zones.
        """
        return ()

    @property
    def supports_footwarming_climate(self) -> bool:
        """Return whether a foot warmer can be controlled as a climate entity."""
        return False

    @property
    def footwarming_climate_sides(self) -> tuple[str, ...]:
        """Return the bed sides exposing foot-warming climate control.

        Empty when the bed has no foot warmer.
        """
        return ()

    @property
    def supports_light_cycle(self) -> bool:
        """Return True if bed supports light cycle control."""
        return False

    @property
    def supports_light_toggle_control(self) -> bool:
        """Return True if the controller exposes a toggle-light command."""
        return type(self).lights_toggle is not BedController.lights_toggle

    @property
    def supports_light_state_feedback(self) -> bool:
        """Return True for an on/off light controlled using reported state."""
        return False

    @property
    def exposes_light_toggle_with_feedback(self) -> bool:
        """Offer the native toggle alongside a light that needs feedback for on/off."""
        return False

    @property
    def exposes_light_toggle_beside_light(self) -> bool:
        """Offer the native toggle alongside a discrete or colour light, as the app does."""
        return False

    @property
    def supports_discrete_light_control(self) -> bool:
        """Return True if bed has separate on/off light commands."""
        return False

    @property
    def light_state_is_assumed(self) -> bool:
        """Return True when discrete light commands have no state readback.

        The on/off light then starts unknown and reports the commanded value
        as assumed state, so a restart or the physical remote is not shown as
        a confirmed state.
        """
        return False

    @property
    def exposes_assumed_toggle_light(self) -> bool:
        """Offer the opt-in estimated on/off entity for a toggle-only light."""
        return True

    @property
    def uses_assumed_light_entity(self) -> bool:
        """Keep the opt-in light and native toggle on a bed with discrete power."""
        return False

    @property
    def light_color_carries_level(self) -> bool:
        """Brightness is part of the colour frame, so the light sends both together.

        The light entity then sends its own colour and brightness with every
        change, instead of a level alone that the controller would have to pair
        with a colour it may not know, for example after a restart.
        """
        return False

    @property
    def supports_explicit_light_on_control(self) -> bool:
        """Return True if bed has a dedicated light-on command.

        Beds with discrete on/off inherently support explicit power-on.
        Toggle-only controllers can override this when they still expose
        an idempotent or otherwise dedicated light-on packet.
        """
        return self.supports_discrete_light_control

    @property
    def supports_explicit_light_off_control(self) -> bool:
        """Return True if the bed has a dedicated light-off command."""
        return self.supports_discrete_light_control

    @property
    def supports_light_color_control(self) -> bool:
        """Return True if bed supports setting light RGB color directly."""
        return False

    @property
    def supports_rgb_turn_on(self) -> bool:
        """Whether one action can apply power, RGB and level and publish its state."""
        return False

    @property
    def publishes_rgb_light_state(self) -> bool:
        """Return whether the controller publishes the complete state of an RGB command."""
        return False

    @property
    def preserves_unknown_rgb_power(self) -> bool:
        """Keep RGB power unknown until the current report establishes it."""
        return False

    @property
    def light_color_control_pending(self) -> bool:
        """Return whether color support still awaits device discovery."""
        return False

    @property
    def has_dynamic_light_color_modes(self) -> bool:
        """Keep one light entity while receiver reports change its color modes."""
        return False

    @property
    def uses_native_rgb_power(self) -> bool:
        """Send explicit RGB settings separately from ordinary power requests."""
        return False

    @property
    def supported_color_mode(self) -> str | None:
        """Return the color mode supported by the light.

        Returns 'rgb', 'rgbw', or None if no color control is supported.
        """
        return None

    @property
    def supported_color_modes(self) -> frozenset[str]:
        """Return all color modes the light entity can safely send.

        Existing controllers expose one mode through ``supported_color_mode``;
        multi-mode controllers can override this property. The light platform
        maps these protocol-neutral values to Home Assistant's ColorMode enum.
        """
        mode = self.supported_color_mode
        if mode not in {"rgb", "rgbw"}:
            return frozenset()
        return frozenset((mode,))

    @property
    def initial_light_turn_on_color(self) -> tuple[int, int, int] | None:
        """For lights powered by color alone, start here and remember the last usable RGB."""
        return None

    @property
    def default_light_rgb_color(self) -> tuple[int, int, int] | None:
        """Return the default RGB color used when turning lights on.

        Beds without direct light color support should return None.
        """
        return None

    @property
    def has_lumbar_support(self) -> bool:
        """Return True if bed has lumbar motor control."""
        return False

    @property
    def has_neck_support(self) -> bool:
        """Return True if bed has neck motor control."""
        return False

    @property
    def has_pillow_support(self) -> bool:
        """Return True if bed has pillow motor control."""
        return False

    @property
    def has_tilt_support(self) -> bool:
        """Return True if bed has tilt motor control."""
        return False

    @property
    def has_hip_support(self) -> bool:
        """Return True if bed has hip motor control."""
        return False

    @property
    def has_bed_height_support(self) -> bool:
        """Return True if bed has bed height (Hi-Lo) control."""
        return False

    @property
    def reports_angles(self) -> bool:
        """Return True when position notifications carry angles the bed type's traits cannot declare.

        For a layout chosen at runtime, such as by the exact Bluetooth name.
        """
        return False

    @property
    def supports_position_feedback(self) -> bool:
        """Return True if bed reports position feedback.

        Defaults to the bed type's ``position_feedback`` trait. Controllers
        override this only to narrow it at runtime, for example after discovery.
        """
        return self.static_traits.position_feedback

    @property
    def reports_percentage_position(self) -> bool:
        """Return whether reported motor positions use a 0-100 percentage scale."""
        return self.static_traits.percentage_positions

    @property
    def requires_notification_channel(self) -> bool:
        """Return True if commands depend on BLE notifications for responses/auth.

        Most controllers only use notifications for position feedback, so they can
        skip subscription when angle sensing is disabled. Controllers that receive
        command acknowledgements, query responses, or authentication handshakes over
        notifications should override this to keep their notify channel active even
        when angle sensing is off.
        """
        return False

    @property
    def startup_verifies_control_access(self) -> bool:
        """Whether successful startup resolves a prior control-authentication error."""
        return True

    @property
    def protocol_diagnostics(self) -> dict[str, Any]:
        """Return protocol state worth reporting in diagnostics/support bundles.

        Controllers that negotiate capabilities, authentication, or variants at
        connect time should override this so a support bundle records what the
        handshake actually resolved to. Never include secrets such as PINs -
        report whether one is configured, not its value.
        """
        return {}

    @property
    def has_dynamic_controller_entities(self) -> bool:
        """Whether notifications can reveal additional entities after setup."""
        return False

    @property
    def has_dynamic_buttons(self) -> bool:
        """Whether notifications can reveal additional buttons after setup."""
        return False

    @property
    def reports_massage_state(self) -> bool:
        """Whether notifications report the state read by massage sensors."""
        return False

    @property
    def memory_slots_recalled_by_presets(self) -> frozenset[int]:
        """Memory slots a named preset button already recalls.

        The preset keeps the recall, so the slot shows only its save.
        """
        return frozenset()

    @property
    def memory_slots_programmed_by_presets(self) -> frozenset[int]:
        """Slots whose controller-declared save button replaces the generic button."""
        return frozenset()

    @property
    def memory_slot_names_allow_blank(self) -> bool:
        """Whether a blank bed-reported memory name replaces the translated one."""
        return False

    @property
    def light_state_starts_off(self) -> bool:
        """Whether an on/off light assumes off until the bed reports otherwise."""
        return False

    @property
    def light_switch_follows_level_intent(self) -> bool:
        """Whether the on/off light shows the app's intended level, not readback."""
        return False

    @property
    def controller_entity_discovery_complete(self) -> bool:
        """Whether setup has finished discovering controller-gated entities."""
        return True

    @property
    def defer_entity_reconciliation(self) -> bool:
        """Keep old registry rows while live commands use a fallback profile."""
        return False

    @property
    def retained_entity_keys(self) -> frozenset[tuple[str, str]]:
        """(platform, key) of entities that appear only once the bed reports them.

        The stale-entity sweep keeps their registry rows while they are not built.
        """
        return frozenset()

    @property
    def live_withdrawal_entity_keys(self) -> frozenset[tuple[str, str]]:
        """Retained (platform, key) pairs to unload when a live builder stops offering them."""
        return frozenset()

    @property
    def unavailable_controller_entity_keys(self) -> tuple[str, ...]:
        """Light/number description keys awaiting current-session permission.

        Retaining an entity's registry identity does not authorize its commands.
        """
        return ()

    @property
    def normal_controls_available(self) -> bool:
        """Whether the live session admits ordinary controls beyond STOP and connection."""
        return True

    def controller_button_available(self, key: str) -> bool:
        """Whether a named action remains valid for current discovered capabilities."""
        return True

    def validate_button_press(self, key: str) -> None:
        """Check a button's runtime constraints before admitting its command."""

    @property
    def replaced_standard_button_keys(self) -> frozenset[str]:
        """Standard buttons supplied as controller specs, with their own metadata."""
        return frozenset()

    @property
    def combined_standard_button_keys(self) -> frozenset[str]:
        """Standard buttons this side presses only as part of a pair's combined button.

        The pair offers the combined button when another side has the button
        itself; the press reaches this side's own control for the same command.
        """
        return frozenset()

    def standard_button_hold_spec(self, key: str) -> ControllerHoldSpec | None:
        """Optional held-control metadata for an existing standard button."""
        return None

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        """Return additional, product-gated actions for the button platform."""
        return ()

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        """Return product controls with immutable options for the selected profile."""
        return ()

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        """Return product controls with immutable ranges for the selected profile."""
        return ()

    @property
    def controller_temperature_specs(self) -> tuple[ControllerTemperatureSpec, ...]:
        """Return zones with power and a measured and target temperature."""
        return ()

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        """Return product on/off settings for the selected profile."""
        return ()

    @property
    def controller_light_specs(self) -> tuple[ControllerLightSpec, ...]:
        """Return additional independently reported lights."""
        return ()

    @property
    def controller_media_player_specs(self) -> tuple[ControllerMediaPlayerSpec, ...]:
        """Return the bed speaker, when it reports its own state."""
        return ()

    @property
    def persisted_app_state(self) -> Mapping[str, Any] | None:
        """App-local state the phone app keeps across restarts, or None.

        The coordinator stores a non-None mapping per physical address, bed
        type and app profile (``persisted_app_state_key`` or the variant; see
        ``app_state_store``, which also states what belongs there rather than
        in the config entry). It hands the mapping back to
        ``restore_persisted_app_state`` whenever a controller is created, saves
        it whenever the controller publishes state, and deletes it when no
        config entry owns the address any more. The address separates the
        sides of a two-address pair; a profile that offers single-address side
        controls would need the side in the key too.
        """
        return None

    @property
    def persisted_app_state_key(self) -> str | None:
        """The app profile owning ``persisted_app_state`` when the protocol variant
        does not identify it (a handset, a model selection, an alias-free profile)."""
        return None

    @property
    def previous_app_state_key(self) -> str | None:
        """An old slot this route may restore when the current slot is empty."""
        return None

    @property
    def explicit_app_state_writes(self) -> bool:
        """Only persist confirmed edits, never autosave a notification's view of them."""
        return False

    def restore_persisted_app_state(self, state: Mapping[str, Any]) -> None:
        """Apply stored app-local state; raise ValueError or TypeError if invalid."""

    def on_app_state_replaced(self) -> None:
        """Retire local callbacks when another controller takes this app-state slot."""

    @property
    def retain_live_controller_offline(self) -> bool:
        """Keep the latest app-state owner for offline callbacks and local controls."""
        return False

    @property
    def requests_connection_recovery(self) -> bool:
        """Whether a user-started background session needs recovery after link loss."""
        return False

    @property
    def owes_stop(self) -> bool:
        """Whether a motor may still run because its stop was never delivered.

        The bed then reconnects even after an intentional disconnect, so that
        startup can send the stop.
        """
        return False

    def on_connection_release(self, reason: str) -> None:
        """End explicit user/session intent before releasing connection resources."""

    def on_gesture_release(self) -> bool | None:
        """Mark gesture release before STOP.

        A lease may return True to finish its normal release in the active
        operation. False retains a separately bounded operation.
        """

    def on_gesture_cancel(self) -> bool | None:
        """Opt into normal gesture-release handling on pointer cancellation.

        The return values follow ``on_gesture_release``. By default the
        scheduler treats pointer cancellation as STOP.
        """

    @property
    def releases_hold_after_prepare(self) -> bool:
        """Whether a hold released during initial link preparation can send its short action."""
        return False

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        """Return controller-state diagnostic sensors exposed by this protocol."""
        return ()

    @property
    def controller_state_binary_sensor_specs(
        self,
    ) -> tuple[ControllerStateBinarySensorSpec, ...]:
        """Return controller-state binary diagnostics exposed by this protocol."""
        return ()

    @property
    def supports_wake_control(self) -> bool:
        """Return True if the app exposes a user-triggered wake/preparation command."""
        return type(self).wake is not BedController.wake

    @property
    def supports_reset_defaults(self) -> bool:
        """Return True if the controller can reset app-controlled defaults."""
        return type(self).reset_defaults is not BedController.reset_defaults

    @property
    def supports_factory_reset(self) -> bool:
        """Return True if the controller exposes a distinct factory reset."""
        return type(self).factory_reset is not BedController.factory_reset

    @property
    def supports_impulse_control(self) -> bool:
        """Return True if the controller exposes impulse massage control."""
        return type(self).impulse_toggle is not BedController.impulse_toggle

    @property
    def supports_massage_wave_frequency_control(self) -> bool:
        """Return True if wave frequency can be stepped up and down."""
        return (
            type(self).massage_wave_frequency_up is not BedController.massage_wave_frequency_up
            and type(self).massage_wave_frequency_down
            is not BedController.massage_wave_frequency_down
        )

    @property
    def supports_automatic_drive(self) -> bool:
        """Return True if automatic drive can be enabled through configuration GATT."""
        return type(self).set_automatic_drive is not BedController.set_automatic_drive

    @property
    def supports_device_rename(self) -> bool:
        """Return True if the BLE device name can be written."""
        return False

    @property
    def device_rename_needs_live_validation(self) -> bool:
        """Whether rename preflight needs current GATT roles or negotiated limits."""
        return False

    @property
    def disconnects_after_rename(self) -> bool:
        """Return True if a rename ends with an intentional disconnect."""
        return False

    @property
    def held_control_options(self) -> tuple[str, ...]:
        """Return controls with a protocol-defined held-command lifecycle."""
        return ()

    @property
    def held_control_options_require_live(self) -> bool:
        """Whether preflight must read held controls from a connected controller."""
        return False

    @property
    def supports_held_control(self) -> bool:
        """Return True when held controls are available."""
        return bool(self.held_control_options)

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        """Reject profile constraints on a declared control before any target moves.

        ``hold_control`` checks membership in ``held_control_options`` first.
        """
        return None

    def hold_control_requires_confirmation(self, control: str, duration_ms: int) -> bool:
        """Whether holding this control for this long can overwrite a saved setting."""
        return False

    @property
    def requires_linked_live_readiness(self) -> bool:
        """Require both physical GATT sessions ready before a linked command starts."""
        return False

    async def async_validate_linked_readiness(self) -> None:
        """Validate the current session without emitting control frames."""
        return None

    @property
    def supports_clock_alarm(self) -> bool:
        """Return whether a weekly clock alarm can be configured."""
        return False

    @property
    def alarm_capability(self) -> AlarmCapability | None:
        """Return what the shared ``set_alarm`` action may send, or None without an alarm."""
        return None

    @property
    def alarm_capability_requires_live(self) -> bool:
        """Whether alarm capability validation needs a reply from the current link."""
        return False

    async def async_prepare_alarm_capability(self) -> None:
        """Wait for the current link's alarm capability before checking a request."""

    @property
    def supports_clock_sync(self) -> bool:
        """Return whether the device clock can be synchronized explicitly."""
        return False

    @property
    def clock_alarm_preset_options(self) -> tuple[str, ...]:
        """Return explicitly selectable actions for a clock alarm."""
        return ()

    @property
    def supports_preset_hold(self) -> bool:
        """Return whether a preset can be held for a bounded duration."""
        return False

    @property
    def held_preset_options(self) -> tuple[str, ...]:
        """Return the presets ``hold_preset`` accepts for this profile."""
        return ()

    @property
    def supports_wake_routine(self) -> bool:
        """Return whether an app-defined wake command sequence is available."""
        return False

    @property
    def supports_automatic_light(self) -> bool:
        """Return whether motion-triggered under-bed lighting can be selected."""
        return False

    @property
    def automatic_light_requires_live_state(self) -> bool:
        """Whether an automatic-light switch needs feedback from the current link."""
        return False

    @property
    def supports_remote_control_lock(self) -> bool:
        """Return whether the protocol exposes a remote-control lock setting."""
        return False

    @property
    def supports_simultaneous_movement(self) -> bool:
        """Return True if two sections can be driven by one protocol command."""
        return False

    @property
    def simultaneous_movement_axes(self) -> tuple[str, ...]:
        """Return the exact axes accepted by simultaneous movement commands."""
        return ()

    @property
    def allow_position_polling_during_commands(self) -> bool:
        """Return True if movement-time position polling is safe for this protocol.

        The coordinator may poll read_non_notifying_positions() while commands are
        being sent. Controllers that use polling writes which can interrupt
        hold-to-run motion should override this to False.
        """
        return True

    @property
    def supports_massage(self) -> bool:
        """Return True if bed supports massage commands."""
        return False

    @property
    def always_offers_massage_intensity(self) -> bool:
        """Whether the strength sliders exist without "Has massage", as released ones did."""
        return False

    @property
    def auto_enable_massage(self) -> bool:
        """Return True if massage entities should be created without user opt-in.

        The ``has_massage`` config option exists because most protocols cannot
        tell whether the frame actually has massage motors. Controllers that do
        know (because the protocol or profile declares it) override this to
        skip asking the user.
        """
        return False

    @property
    def supports_massage_off_control(self) -> bool:
        """Return True if the controller exposes a massage-off command."""
        return type(self).massage_off is not BedController.massage_off

    @property
    def supports_massage_toggle_control(self) -> bool:
        """Return True if the controller exposes a massage toggle/start command."""
        return type(self).massage_toggle is not BedController.massage_toggle

    @property
    def supports_massage_intensity_step_control(self) -> bool:
        """Return True if the controller exposes overall massage up/down commands."""
        return (
            type(self).massage_intensity_up is not BedController.massage_intensity_up
            and type(self).massage_intensity_down is not BedController.massage_intensity_down
        )

    @property
    def supports_massage_intensity_up_control(self) -> bool:
        """Return True if the controller exposes an overall massage increase."""
        return self.supports_massage_intensity_step_control

    @property
    def supports_head_massage_toggle_control(self) -> bool:
        """Return True if the controller exposes head-zone massage toggle control."""
        return type(self).massage_head_toggle is not BedController.massage_head_toggle

    @property
    def supports_head_massage_intensity_step_control(self) -> bool:
        """Return True if the controller exposes head-zone massage up/down commands."""
        return (
            type(self).massage_head_up is not BedController.massage_head_up
            and type(self).massage_head_down is not BedController.massage_head_down
        )

    @property
    def supports_head_massage_intensity_up_control(self) -> bool:
        """Return True if the head-zone intensity can be increased."""
        return self.supports_head_massage_intensity_step_control

    @property
    def supports_foot_massage_toggle_control(self) -> bool:
        """Return True if the controller exposes foot-zone massage toggle control."""
        return type(self).massage_foot_toggle is not BedController.massage_foot_toggle

    @property
    def supports_foot_massage_intensity_step_control(self) -> bool:
        """Return True if the controller exposes foot-zone massage up/down commands."""
        return (
            type(self).massage_foot_up is not BedController.massage_foot_up
            and type(self).massage_foot_down is not BedController.massage_foot_down
        )

    @property
    def supports_foot_massage_intensity_up_control(self) -> bool:
        """Return True if the foot-zone intensity can be increased."""
        return self.supports_foot_massage_intensity_step_control

    @property
    def supports_massage_mode_step_control(self) -> bool:
        """Return True if the controller exposes a massage mode-cycle command."""
        return type(self).massage_mode_step is not BedController.massage_mode_step

    @property
    def lounge_is_named_reading(self) -> bool:
        """Return True when the app calls its lounge position Reading."""
        return False

    @property
    def massage_mode_step_is_timer(self) -> bool:
        """Return True when the shared mode-step action advances a timer."""
        return False

    @property
    def supports_massage_wave_direction_control(self) -> bool:
        """Return True if the controller exposes next/previous wave controls."""
        return False

    @property
    def supports_massage_intensity_preset_control(self) -> bool:
        """Return True if the controller exposes discrete intensity presets."""
        return False

    @property
    def supports_motor_control(self) -> bool:
        """Return True if bed supports direct motor control (up/down/stop).

        Some beds (like Jiecang) only support preset positions, not
        individual motor movement commands.
        """
        return True

    @property
    def supports_sync(self) -> bool:
        """Return True if the bed can re-sync both sides of a split base."""
        return False

    @property
    def supports_child_lock(self) -> bool:
        """Return True if the bed can toggle a handset child lock."""
        return False

    @property
    def supports_synchro(self) -> bool:
        """Return True if the bed can link the movement of both bed halves."""
        return False

    @property
    def supports_auxiliary_action(self) -> bool:
        """Return True if the bed exposes a profile-defined auxiliary action."""
        return False

    @property
    def supports_control_mode_press_and_hold(self) -> bool:
        """Return whether selecting hold mode is safe on this controller."""
        return self.supports_control_mode_configuration

    @property
    def supports_control_mode_configuration(self) -> bool:
        """Return True if the bed can switch between press-control modes."""
        return (
            type(self).set_control_mode_press_and_hold
            is not BedController.set_control_mode_press_and_hold
            and type(self).set_control_mode_press_and_release
            is not BedController.set_control_mode_press_and_release
        )

    @property
    def has_discrete_motor_control(self) -> bool:
        """Return True if bed uses discrete (button-press) motor control.

        Discrete motor control means each command moves the motor a small
        amount (like pressing a button), rather than continuous movement
        that requires a stop command. Beds with discrete control should
        expose button entities instead of cover entities for motor control.
        """
        return False

    @property
    def supports_stop_all(self) -> bool:
        """Return True if bed supports a stop-all command.

        Some beds (like Keeson) don't have a dedicated stop command -
        motors stop automatically when commands stop being sent.
        """
        return True

    @property
    def memory_slot_count(self) -> int:
        """Return the number of memory preset slots supported.

        Override in subclasses. Common values:
        - 0: No memory presets (Octo, Serta, Nectar, MattressFirm)
        - 2: Memory 1-2 (Jiecang, MotoSleep, DewertOkin, Linak)
        - 4: Memory 1-4 (Keeson, Reverie)
        """
        return 0

    @property
    def supports_memory_programming(self) -> bool:
        """Return True if bed supports programming memory positions via BLE.

        Some beds have read-only memory presets (can recall but not save).
        Override in subclasses that support programming.
        """
        return False

    @property
    def supports_memory_naming(self) -> bool:
        """Whether favorite labels can be edited through the shared action."""
        return False

    async def name_memory(self, slot: int, name: str) -> None:
        raise self.not_supported("favorite names")

    async def forget_memory(self, slot: int) -> None:
        raise self.not_supported("forgetting favorites")

    async def prepare_device_rename(self, name: str) -> None:
        """Persist app-owned name intent before the shared action writes devices."""

    @property
    def memory_slot_names(self) -> tuple[str | None, ...]:
        """Return per-slot display names discovered from the bed.

        Indexed from slot 1, so element 0 names memory slot 1. ``None`` (or a
        short tuple) means the bed reported no name for that slot and the
        generic "Memory N" label should stand. Empty by default: most protocols
        have no concept of a named slot.
        """
        return ()

    @property
    def preset_button_names(self) -> Mapping[str, str]:
        """What this bed's remote calls a standard preset button, by the button's key."""
        return {}

    def validate_memory_recall(self, memory_num: int) -> None:
        """Preflight local recall requirements before any target starts moving."""
        if not self.is_memory_slot_recallable(memory_num):
            raise ValueError("This memory slot is unavailable")

    def validate_memory_programming(self, memory_num: int) -> None:
        """Check live restrictions on an otherwise programmable memory slot."""

    def is_memory_slot_recallable(self, memory_num: int) -> bool:
        """Return whether this slot has a native recall action."""
        return self.supports_memory_presets and 1 <= memory_num <= self.memory_slot_count

    def is_memory_slot_programmable(self, memory_num: int) -> bool:
        """Return whether a specific 1-based memory slot can be overwritten.

        Defaults to the controller-wide capability. Override where the bed
        reports per-slot protection, so a locked slot does not get a Save
        button that the hardware would refuse.
        """
        return self.supports_memory_programming

    @property
    def foundation_preset_sides(self) -> tuple[str, ...]:
        """Return the bed sides exposing named foundation presets.

        Distinct from numbered memory slots: these beds recall presets by name
        (``foundation_preset_options``) rather than by slot index. Empty when
        the bed has no named presets.
        """
        return ()

    @property
    def foundation_preset_options(self) -> list[str]:
        """Return the selectable named foundation presets, e.g. ``["flat", "zero_g"]``."""
        return []

    @property
    def supports_sleep_number_setting(self) -> bool:
        """Return True if the bed exposes an air-chamber firmness setting."""
        return False

    @property
    def sleep_number_setting_sides(self) -> tuple[str, ...]:
        """Return the bed sides with independently adjustable firmness.

        Empty for single-chamber beds, which expose one setting via
        ``supports_sleep_number_setting`` instead.
        """
        return ()

    async def set_sleep_number_setting(self, value: int) -> None:
        """Set the single air chamber's firmness."""
        raise NotImplementedError("Sleep Number setting not supported on this bed")

    async def set_sleep_number_setting_for_side(self, side: str, value: int) -> None:
        """Set one side's air chamber firmness."""
        raise NotImplementedError("Sleep Number setting not supported on this bed")

    async def set_foundation_preset_for_side(self, side: str, preset: str) -> None:
        """Recall a named foundation preset on one side."""
        raise NotImplementedError("Foundation presets not supported on this bed")

    @property
    def supports_thermal_climate(self) -> bool:
        """Return True if the bed exposes heating/cooling climate control."""
        return False

    @property
    def thermal_timer_options(self) -> list[str]:
        """Return the selectable thermal climate timer options."""
        return []

    @property
    def footwarming_timer_options(self) -> list[str]:
        """Return the selectable foot-warming timer options."""
        return []

    async def turn_thermal_on(self) -> None:
        """Turn the thermal climate on."""
        raise NotImplementedError("Thermal climate not supported on this bed")

    async def turn_thermal_off(self) -> None:
        """Turn the thermal climate off."""
        raise NotImplementedError("Thermal climate not supported on this bed")

    async def turn_thermal_on_for_side(self, side: str) -> None:
        """Turn one side's thermal climate on."""
        raise NotImplementedError("Thermal climate not supported on this bed")

    async def turn_thermal_off_for_side(self, side: str) -> None:
        """Turn one side's thermal climate off."""
        raise NotImplementedError("Thermal climate not supported on this bed")

    async def set_thermal_preset(self, preset: str, hvac_mode: str | None = None) -> None:
        """Set the thermal climate preset."""
        raise NotImplementedError("Thermal climate not supported on this bed")

    async def set_thermal_preset_for_side(
        self, side: str, preset: str, hvac_mode: str | None = None
    ) -> None:
        """Set one side's thermal climate preset."""
        raise NotImplementedError("Thermal climate not supported on this bed")

    async def set_thermal_timer(self, timer_option: str) -> None:
        """Set the thermal climate timer."""
        raise NotImplementedError("Thermal climate not supported on this bed")

    async def set_thermal_timer_for_side(self, side: str, timer_option: str) -> None:
        """Set one side's thermal climate timer."""
        raise NotImplementedError("Thermal climate not supported on this bed")

    async def turn_footwarming_on(self) -> None:
        """Turn the foot warmer on."""
        raise NotImplementedError("Foot warming not supported on this bed")

    async def turn_footwarming_off(self) -> None:
        """Turn the foot warmer off."""
        raise NotImplementedError("Foot warming not supported on this bed")

    async def turn_footwarming_on_for_side(self, side: str) -> None:
        """Turn one side's foot warmer on."""
        raise NotImplementedError("Foot warming not supported on this bed")

    async def turn_footwarming_off_for_side(self, side: str) -> None:
        """Turn one side's foot warmer off."""
        raise NotImplementedError("Foot warming not supported on this bed")

    async def set_footwarming_preset(self, preset: str) -> None:
        """Set the foot warmer preset."""
        raise NotImplementedError("Foot warming not supported on this bed")

    async def set_footwarming_preset_for_side(self, side: str, preset: str) -> None:
        """Set one side's foot warmer preset."""
        raise NotImplementedError("Foot warming not supported on this bed")

    async def set_footwarming_timer(self, timer_option: str) -> None:
        """Set the foot warmer timer."""
        raise NotImplementedError("Foot warming not supported on this bed")

    async def set_footwarming_timer_for_side(self, side: str, timer_option: str) -> None:
        """Set one side's foot warmer timer."""
        raise NotImplementedError("Foot warming not supported on this bed")

    @property
    def sleep_number_setting_min(self) -> int:
        """Return the minimum firmness value."""
        return 5

    @property
    def sleep_number_setting_max(self) -> int:
        """Return the maximum firmness value."""
        return 100

    @property
    def sleep_number_setting_step(self) -> int:
        """Return the firmness adjustment step."""
        return 5

    @property
    def motor_translation_keys(self) -> dict[str, str] | None:
        """Return custom translation keys for motor cover entities, or None for defaults.

        Override in subclasses where motor labels differ from the standard naming.
        The dict maps motor key (e.g., "head", "feet", "tilt") to a translation key
        (e.g., "keeson_back", "keeson_legs", "keeson_head").
        """
        return None

    @property
    def position_number_specs(self) -> tuple[PositionNumberSpec, ...]:
        """Return the position sliders to expose for this controller.

        The default is the standard back/legs/head/feet layout in degrees, scaled
        to the user's configured angle limits and gated on motor_count.
        Controllers override when the hardware reports percentages instead of
        angles, drives a different set of axes, or labels a motor differently
        from the axis its firmware reports.

        Only consulted for beds that report position feedback -- see
        ``BedTraits.position_feedback``. Deliberately not derived from
        ``motor_control_specs``: that describes every axis the remote can drive,
        which is a broader set than the axes the bed reports a position for.
        """
        motor_count = self._coordinator.motor_count
        return tuple(
            build_position_number_spec(
                axis,
                max_value=self._coordinator.get_max_angle(axis),
                unit=POSITION_UNIT_DEGREES,
            )
            for axis, required_motors in _STANDARD_POSITION_AXES
            if motor_count >= required_motors
        )

    @property
    def motor_max_angles(self) -> dict[str, float]:
        """Return per-axis travel limits that differ from the standard defaults.

        The standard limits are 68 degrees for back/head and 45 for legs/feet.
        Frames whose hardware travels a different range declare axis key ->
        degrees in their bed traits, which also hold while disconnected.
        """
        return dict(self.static_traits.max_angles)

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        """Return motor controls that should be exposed for this controller."""
        translation_overrides = self.motor_translation_keys or {}
        max_angle_overrides = self.motor_max_angles
        motor_count = self._coordinator.motor_count

        def _spec(
            key: str,
            open_fn: MotorCommandCallable,
            close_fn: MotorCommandCallable,
            stop_fn: MotorCommandCallable,
            *,
            position_key: str | None = None,
            max_angle: int = 68,
        ) -> MotorControlSpec:
            return MotorControlSpec(
                key=key,
                translation_key=translation_overrides.get(key, key),
                open_fn=open_fn,
                close_fn=close_fn,
                stop_fn=stop_fn,
                position_key=position_key,
                max_angle=max_angle_overrides.get(key, max_angle),
            )

        specs = [
            _spec(
                "back",
                lambda ctrl: ctrl.move_back_up(),
                lambda ctrl: ctrl.move_back_down(),
                lambda ctrl: ctrl.move_back_stop(),
            ),
            _spec(
                "legs",
                lambda ctrl: ctrl.move_legs_up(),
                lambda ctrl: ctrl.move_legs_down(),
                lambda ctrl: ctrl.move_legs_stop(),
                max_angle=45,
            ),
        ]

        if motor_count >= 3:
            specs.append(
                _spec(
                    "head",
                    lambda ctrl: ctrl.move_head_up(),
                    lambda ctrl: ctrl.move_head_down(),
                    lambda ctrl: ctrl.move_head_stop(),
                )
            )

        if motor_count >= 4:
            specs.append(
                _spec(
                    "feet",
                    lambda ctrl: ctrl.move_feet_up(),
                    lambda ctrl: ctrl.move_feet_down(),
                    lambda ctrl: ctrl.move_feet_stop(),
                    max_angle=45,
                )
            )

        if self.has_lumbar_support:
            specs.append(
                _spec(
                    "lumbar",
                    lambda ctrl: ctrl.move_lumbar_up(),
                    lambda ctrl: ctrl.move_lumbar_down(),
                    lambda ctrl: ctrl.move_lumbar_stop(),
                    max_angle=30,
                )
            )

        if self.has_pillow_support:
            specs.append(
                _spec(
                    "pillow",
                    lambda ctrl: ctrl.move_pillow_up(),
                    lambda ctrl: ctrl.move_pillow_down(),
                    lambda ctrl: ctrl.move_pillow_stop(),
                )
            )

        if self.has_tilt_support:
            specs.append(
                _spec(
                    "tilt",
                    lambda ctrl: ctrl.move_tilt_up(),
                    lambda ctrl: ctrl.move_tilt_down(),
                    lambda ctrl: ctrl.move_tilt_stop(),
                    max_angle=45,
                )
            )

        if self.has_hip_support:
            specs.append(
                _spec(
                    "hip",
                    lambda ctrl: ctrl.move_hip_up(),
                    lambda ctrl: ctrl.move_hip_down(),
                    lambda ctrl: ctrl.move_hip_stop(),
                    max_angle=45,
                )
            )

        if self.has_bed_height_support:
            specs.append(
                _spec(
                    "bed_height",
                    lambda ctrl: ctrl.move_bed_height_up(),
                    lambda ctrl: ctrl.move_bed_height_down(),
                    lambda ctrl: ctrl.move_bed_height_stop(),
                )
            )

        return tuple(specs)

    @property
    def estimated_position_motor_groups(self) -> Mapping[str, tuple[str, ...]]:
        """Map motor control keys to the motors a travel-time estimate can follow.

        Only protocols with reliable directional movement and a defined end
        declare this: a protocol STOP, or the end of a held-command refresh for
        a protocol whose motors run only while it repeats. Each estimated motor
        maps to itself; a combined control maps to every motor it drives, and a
        control that drives no estimated motor maps to ``()``. Using a motor
        control missing from the map makes the bed's estimates unknown. The
        default declares no motors.
        """
        return {}

    @property
    def estimated_movement_requires_delivery(self) -> bool:
        """Whether estimates require a counted direction frame to credit travel."""
        return False

    # Lumbar motor control (optional - only some beds have this)

    async def move_lumbar_up(self) -> None:
        """Move lumbar motor up for a short duration, then stop.

        Raises:
            NotImplementedError: If the bed doesn't have lumbar motor
        """
        raise NotImplementedError("Lumbar motor not supported on this bed")

    async def move_lumbar_down(self) -> None:
        """Move lumbar motor down for a short duration, then stop.

        Raises:
            NotImplementedError: If the bed doesn't have lumbar motor
        """
        raise NotImplementedError("Lumbar motor not supported on this bed")

    async def move_lumbar_stop(self) -> None:
        """Immediately stop lumbar motor movement.

        Raises:
            NotImplementedError: If the bed doesn't have lumbar motor
        """
        raise NotImplementedError("Lumbar motor not supported on this bed")

    # Neck motor control (optional - only some beds have this)

    async def move_neck_up(self) -> None:
        """Move neck motor up for a short duration, then stop.

        Raises:
            NotImplementedError: If the bed doesn't have neck motor
        """
        raise NotImplementedError("Neck motor not supported on this bed")

    async def move_neck_down(self) -> None:
        """Move neck motor down for a short duration, then stop.

        Raises:
            NotImplementedError: If the bed doesn't have neck motor
        """
        raise NotImplementedError("Neck motor not supported on this bed")

    async def move_neck_stop(self) -> None:
        """Immediately stop neck motor movement.

        Raises:
            NotImplementedError: If the bed doesn't have neck motor
        """
        raise NotImplementedError("Neck motor not supported on this bed")

    # Pillow motor control (optional - only some beds have this)

    async def move_pillow_up(self) -> None:
        """Move pillow motor up for a short duration, then stop.

        Raises:
            NotImplementedError: If the bed doesn't have pillow motor
        """
        raise NotImplementedError("Pillow motor not supported on this bed")

    async def move_pillow_down(self) -> None:
        """Move pillow motor down for a short duration, then stop.

        Raises:
            NotImplementedError: If the bed doesn't have pillow motor
        """
        raise NotImplementedError("Pillow motor not supported on this bed")

    async def move_pillow_stop(self) -> None:
        """Immediately stop pillow motor movement.

        Raises:
            NotImplementedError: If the bed doesn't have pillow motor
        """
        raise NotImplementedError("Pillow motor not supported on this bed")

    # Tilt motor control (optional - only some beds have this)

    async def move_tilt_up(self) -> None:
        """Move tilt motor up for a short duration, then stop.

        Raises:
            NotImplementedError: If the bed doesn't have tilt motor
        """
        raise NotImplementedError("Tilt motor not supported on this bed")

    async def move_tilt_down(self) -> None:
        """Move tilt motor down for a short duration, then stop.

        Raises:
            NotImplementedError: If the bed doesn't have tilt motor
        """
        raise NotImplementedError("Tilt motor not supported on this bed")

    async def move_tilt_stop(self) -> None:
        """Immediately stop tilt motor movement.

        Raises:
            NotImplementedError: If the bed doesn't have tilt motor
        """
        raise NotImplementedError("Tilt motor not supported on this bed")

    # Hip motor control (optional - only some beds have this)

    async def move_hip_up(self) -> None:
        """Move hip motor up for a short duration, then stop.

        Raises:
            NotImplementedError: If the bed doesn't have hip motor
        """
        raise NotImplementedError("Hip motor not supported on this bed")

    async def move_hip_down(self) -> None:
        """Move hip motor down for a short duration, then stop.

        Raises:
            NotImplementedError: If the bed doesn't have hip motor
        """
        raise NotImplementedError("Hip motor not supported on this bed")

    async def move_hip_stop(self) -> None:
        """Immediately stop hip motor movement.

        Raises:
            NotImplementedError: If the bed doesn't have hip motor
        """
        raise NotImplementedError("Hip motor not supported on this bed")

    # Bed height (Hi-Lo) control (optional - raises/lowers entire bed frame)

    async def move_bed_height_up(self) -> None:
        """Raise entire bed frame (Hi-Lo up).

        Raises:
            NotImplementedError: If the bed doesn't have bed height control
        """
        raise NotImplementedError("Bed height control not supported on this bed")

    async def move_bed_height_down(self) -> None:
        """Lower entire bed frame (Hi-Lo down).

        Raises:
            NotImplementedError: If the bed doesn't have bed height control
        """
        raise NotImplementedError("Bed height control not supported on this bed")

    async def move_bed_height_stop(self) -> None:
        """Immediately stop bed height movement.

        Raises:
            NotImplementedError: If the bed doesn't have bed height control
        """
        raise NotImplementedError("Bed height control not supported on this bed")

    # Optional preset methods (may not be available on all beds)
    # These raise NotImplementedError by default. Subclasses override if supported.

    async def preset_zero_g(self) -> None:
        """Move bed to zero gravity position (legs elevated, head slightly raised).

        Raises:
            NotImplementedError: If the bed doesn't support this preset
        """
        raise NotImplementedError("Zero gravity preset not supported on this bed")

    async def preset_anti_snore(self) -> None:
        """Move bed to anti-snore position (head elevated).

        Raises:
            NotImplementedError: If the bed doesn't support this preset
        """
        raise NotImplementedError("Anti-snore preset not supported on this bed")

    async def preset_reading(self) -> None:
        """Move bed to a Reading position when the selected app exposes it."""
        raise NotImplementedError("Reading preset not supported on this bed")

    async def preset_lounge(self) -> None:
        """Move bed to the lounge position."""
        raise NotImplementedError("Lounge preset not supported on this bed")

    async def preset_swing(self) -> None:
        """Start the physical swing/rocking mode."""
        raise NotImplementedError("Swing mode not supported on this bed")

    async def preset_incline(self) -> None:
        """Move bed to the incline position."""
        raise NotImplementedError("Incline preset not supported on this bed")

    async def auxiliary_action(self) -> None:
        """Run the profile-defined auxiliary action."""
        raise NotImplementedError("Auxiliary action not supported on this bed")

    async def preset_tv(self) -> None:
        """Move bed to TV/lounge position.

        Raises:
            NotImplementedError: If the bed doesn't support this preset
        """
        raise NotImplementedError("TV preset not supported on this bed")

    async def preset_both_up(self) -> None:
        """Move both head and legs up simultaneously.

        Raises:
            NotImplementedError: If the bed doesn't support this preset
        """
        raise NotImplementedError("Both up preset not supported on this bed")

    async def preset_relaxing_bedtime(self) -> None:
        """Move the bed to its relaxing-bedtime preset."""
        raise NotImplementedError("Relaxing-bedtime preset not supported on this bed")

    async def sync_positions(self) -> None:
        """Run the controller's synchronization action."""
        raise NotImplementedError("Synchronization not supported on this bed")

    async def child_lock_toggle(self) -> None:
        """Run the controller's child-lock action."""
        raise NotImplementedError("Child lock not supported on this bed")

    async def set_control_mode_press_and_hold(self) -> None:
        """Require controls to remain pressed while their action runs."""
        raise NotImplementedError("Control mode configuration not supported on this bed")

    async def set_control_mode_press_and_release(self) -> None:
        """Allow controls to continue their action after they are released."""
        raise NotImplementedError("Control mode configuration not supported on this bed")

    # Feature methods (may not be available on all beds)

    async def wake(self) -> None:
        """Send a user-triggered protocol wake/preparation command."""
        raise NotImplementedError("Wake control not supported on this bed")

    async def reset_defaults(self) -> None:
        """Reset controller defaults."""
        raise NotImplementedError("Reset defaults not supported on this bed")

    async def factory_reset(self) -> None:
        """Perform a distinct protocol-level factory reset."""
        raise NotImplementedError("Factory reset not supported on this bed")

    async def impulse_toggle(self) -> None:
        """Toggle impulse massage mode."""
        raise NotImplementedError("Impulse control not supported on this bed")

    async def set_automatic_drive(self, enabled: bool) -> None:
        """Enable or disable automatic drive."""
        raise NotImplementedError("Automatic drive not supported on this bed")

    async def rename_device(self, name: str) -> None:
        """Write a protocol-supported BLE device name."""
        raise NotImplementedError("Device rename not supported on this bed")

    def validate_device_rename(self, name: str) -> None:
        """Reject a name before any target of a multi-target rename writes."""
        return None

    async def set_automatic_light(self, enabled: bool) -> None:
        """Enable or disable automatic under-bed lighting."""
        raise NotImplementedError("Automatic lighting not supported on this bed")

    async def set_remote_control_lock(self, enabled: bool) -> None:
        """Enable or disable the receiver's remote-control lock setting."""
        raise NotImplementedError("Remote-control lock is not supported on this bed")

    async def configure_clock_alarm(
        self,
        *,
        enabled: bool,
        weekdays: Sequence[int],
        hour: int,
        minute: int,
        preset: str,
        head_level: int = 0,
        foot_level: int = 0,
    ) -> None:
        """Configure a weekly alarm with Monday numbered zero."""
        raise NotImplementedError("Clock alarm not supported on this bed")

    def validate_alarm(self, alarm: AlarmRequest) -> None:
        """Reject a request this bed cannot encode, before any target writes.

        Raise ``ValueError`` with a message that says what to change.
        """
        return None

    async def prepare_alarm_capability(self, alarm: AlarmRequest) -> tuple[int, int] | None:
        """Read current link options and optionally return a prepared record identity."""
        return None

    async def check_alarm(self, alarm: AlarmRequest) -> None:
        """Check an alarm against the bed's reported state, for ``live_check`` beds."""
        return None

    def alarm_record_identity(self, alarm: AlarmRequest) -> tuple[int, int] | None:
        """Bind a live slot to its reported receiver for subsequent dispatch."""
        return None

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        """Write one alarm. The default suits beds built on ``configure_clock_alarm``."""
        await self.configure_clock_alarm(
            enabled=alarm.enabled,
            weekdays=alarm.weekdays,
            hour=alarm.hour,
            minute=alarm.minute,
            preset=alarm.wake_action,
            head_level=alarm.head_massage_level,
            foot_level=alarm.foot_massage_level,
        )

    def validate_clock_sync(self) -> None:
        """Validate profile-specific clock requirements before any target writes."""
        return None

    async def sync_clock(self) -> None:
        """Synchronize the device clock to Home Assistant's local time."""
        raise NotImplementedError("Clock synchronization not supported on this bed")

    async def execute_wake_routine(
        self,
        *,
        preset: str,
        head_level: int = 0,
        foot_level: int = 0,
    ) -> None:
        """Execute a proven wake sequence without scheduling a local alarm."""
        raise NotImplementedError("Wake routine not supported on this bed")

    async def stop_wake_routine(self) -> None:
        """Stop active wake massage without changing the stored alarm schedule."""
        raise NotImplementedError("Wake routine not supported on this bed")

    async def hold_preset(self, preset: str, duration_ms: int) -> None:
        """Hold a preset using the protocol's refresh and release lifecycle."""
        raise NotImplementedError("Held preset not supported on this bed")

    async def hold_control(self, control: str, duration_ms: int) -> None:
        """Hold a supported control for a bounded duration, then release it."""
        raise NotImplementedError("Held controls not supported on this bed")

    async def move_simultaneously(
        self,
        first_axis: str,
        first_up: bool,
        second_axis: str,
        second_up: bool,
        duration_ms: int | None = None,
    ) -> None:
        """Move two protocol-defined sections with one command."""
        raise NotImplementedError("Simultaneous movement not supported on this bed")

    async def set_synchro(self, enabled: bool) -> None:
        """Enable or disable synchronized movement of both bed halves.

        Raises:
            NotImplementedError: If the bed doesn't support synchro mode
        """
        raise NotImplementedError("Synchro mode not supported on this bed")

    async def lights_on(self) -> None:
        """Turn on under-bed lights.

        Raises:
            NotImplementedError: If the bed doesn't have controllable lights
        """
        await self._toggle_light_to(True)

    async def lights_off(self) -> None:
        """Turn off under-bed lights.

        Raises:
            NotImplementedError: If the bed doesn't have controllable lights
        """
        await self._toggle_light_to(False)

    async def _toggle_light_to(self, on: bool) -> None:
        """Switch a toggle-only light by the state the bed reports.

        Serves a bed that declares ``supports_light_state_feedback`` and
        publishes ``UNDER_BED_LIGHTS_ON``.
        """
        if not (self.supports_light_state_feedback and self.supports_light_toggle_control):
            raise NotImplementedError("Light control not supported on this bed")
        state = self._coordinator.controller_state
        if not await self.await_report(
            lambda: state.get(UNDER_BED_LIGHTS_ON) is not None, self.async_refresh_diagnostics
        ):
            if self._coordinator.cancel_command.is_set():
                return
            raise invalid("light_state_unknown")
        reported = state.get(UNDER_BED_LIGHTS_ON)
        if reported is not on:
            await self._apply_light_toggle(on)

    async def await_report(
        self,
        known: Callable[[], bool],
        ask: Callable[[], Awaitable[object]] | None = None,
    ) -> bool:
        """Wait briefly for state a fresh link has not reported yet.

        A disconnect forgets reported state, so the first control after a
        reconnect can run before the bed answers what was asked on connect.
        ``ask`` sends a query the bed already understands; it only prepares the
        control, so its frames are not counted as the command's own. Returns
        whether the state is known; a STOP during the wait wins over a report
        that arrived with it, so the caller stops rather than acts.
        """
        if known():
            return True
        if ask is not None:
            with command_frames_not_counted():
                await ask()
        loop = asyncio.get_running_loop()
        deadline = loop.time() + LIGHT_REPORT_WAIT_SECONDS
        cancel = self._coordinator.cancel_command
        while not known() and loop.time() < deadline and not cancel.is_set():
            await asyncio.sleep(0.05)
        return known() and not cancel.is_set()

    async def _apply_light_toggle(self, on: bool) -> None:
        """Toggle and publish the intended state until the next report."""
        with self.sent_state(UNDER_BED_LIGHTS_ON(on)):
            await self.lights_toggle()

    async def lights_toggle(self) -> None:
        """Toggle under-bed lights.

        Raises:
            NotImplementedError: If the bed doesn't have controllable lights
        """
        raise NotImplementedError("Light control not supported on this bed")

    async def underbed_lights_on(self) -> None:
        """Turn on dedicated under-bed lights.

        Raises:
            NotImplementedError: If the bed doesn't support dedicated under-bed lights
        """
        raise NotImplementedError("Under-bed light control not supported on this bed")

    async def underbed_lights_off(self) -> None:
        """Turn off dedicated under-bed lights.

        Raises:
            NotImplementedError: If the bed doesn't support dedicated under-bed lights
        """
        raise NotImplementedError("Under-bed light control not supported on this bed")

    async def underbed_lights_toggle(self) -> None:
        """Toggle dedicated under-bed lights.

        Raises:
            NotImplementedError: If the bed doesn't support dedicated under-bed lights
        """
        raise NotImplementedError("Under-bed light control not supported on this bed")

    async def massage_off(self) -> None:
        """Turn off all massage motors.

        Raises:
            NotImplementedError: If the bed doesn't have massage
        """
        raise NotImplementedError("Massage not supported on this bed")

    async def massage_toggle(self) -> None:
        """Toggle massage on/off.

        Raises:
            NotImplementedError: If the bed doesn't have massage
        """
        raise NotImplementedError("Massage not supported on this bed")

    async def massage_head_toggle(self) -> None:
        """Toggle head massage zone.

        Raises:
            NotImplementedError: If the bed doesn't have head massage
        """
        raise NotImplementedError("Head massage not supported on this bed")

    async def massage_foot_toggle(self) -> None:
        """Toggle foot massage zone.

        Raises:
            NotImplementedError: If the bed doesn't have foot massage
        """
        raise NotImplementedError("Foot massage not supported on this bed")

    async def massage_intensity_up(self) -> None:
        """Increase overall massage intensity.

        Raises:
            NotImplementedError: If the bed doesn't support intensity control
        """
        raise NotImplementedError("Massage intensity control not supported on this bed")

    async def massage_intensity_down(self) -> None:
        """Decrease overall massage intensity.

        Raises:
            NotImplementedError: If the bed doesn't support intensity control
        """
        raise NotImplementedError("Massage intensity control not supported on this bed")

    async def massage_head_up(self) -> None:
        """Increase head massage intensity.

        Raises:
            NotImplementedError: If the bed doesn't support head massage intensity
        """
        raise NotImplementedError("Head massage intensity not supported on this bed")

    async def massage_head_down(self) -> None:
        """Decrease head massage intensity.

        Raises:
            NotImplementedError: If the bed doesn't support head massage intensity
        """
        raise NotImplementedError("Head massage intensity not supported on this bed")

    async def massage_foot_up(self) -> None:
        """Increase foot massage intensity.

        Raises:
            NotImplementedError: If the bed doesn't support foot massage intensity
        """
        raise NotImplementedError("Foot massage intensity not supported on this bed")

    async def massage_foot_down(self) -> None:
        """Decrease foot massage intensity.

        Raises:
            NotImplementedError: If the bed doesn't support foot massage intensity
        """
        raise NotImplementedError("Foot massage intensity not supported on this bed")

    async def massage_mode_step(self) -> None:
        """Cycle through massage patterns/modes.

        Raises:
            NotImplementedError: If the bed doesn't support massage modes
        """
        raise NotImplementedError("Massage modes not supported on this bed")

    async def massage_wave_next(self) -> None:
        """Select the next massage wave pattern."""
        raise NotImplementedError("Massage wave direction not supported on this bed")

    async def massage_wave_previous(self) -> None:
        """Select the previous massage wave pattern."""
        raise NotImplementedError("Massage wave direction not supported on this bed")

    async def massage_wave_frequency_up(self) -> None:
        """Increase massage wave frequency."""
        raise NotImplementedError("Massage wave frequency not supported on this bed")

    async def massage_wave_frequency_down(self) -> None:
        """Decrease massage wave frequency."""
        raise NotImplementedError("Massage wave frequency not supported on this bed")

    async def set_massage_intensity_preset(self, level: int) -> None:
        """Select a discrete massage intensity preset."""
        raise NotImplementedError("Massage intensity presets not supported on this bed")

    # Massage intensity and timer control (optional - for beds with direct control)

    @property
    def supports_massage_intensity_control(self) -> bool:
        """Return True if bed supports setting massage intensity directly.

        When True, the bed can set specific intensity levels (0-10) rather than
        just stepping up/down. This enables number entity sliders for massage.
        """
        return False

    @property
    def massage_intensity_zones(self) -> list[str]:
        """Return list of massage zones that support direct intensity control.

        Possible zones: "head", "foot", "wave", "lumbar"
        Override in subclasses that support direct intensity control.
        """
        return []

    @property
    def massage_intensity_max(self) -> int:
        """Return maximum intensity level for massage zones.

        Most beds use 0-10, some use 0-6. Default is 10.
        """
        return 10

    def massage_intensity_min(self, zone: str) -> int:
        """Return the lowest level ``zone`` accepts; 0 is off where the zone can turn off."""
        del zone
        return 0

    def massage_intensity_available(self, zone: str) -> bool:
        """Return whether ``zone``'s level can be set right now."""
        del zone
        return True

    @property
    def supports_massage_timer(self) -> bool:
        """Return True if bed supports setting massage timer directly."""
        return False

    @property
    def massage_timer_is_assumed(self) -> bool:
        """Whether the timer select echoes commands without bed readback."""
        return False

    @property
    def massage_timer_distinguishes_unknown(self) -> bool:
        """Whether an unknown duration must stay distinct from a reported Off."""
        return False

    @property
    def massage_timer_options(self) -> list[int]:
        """Return available timer durations in minutes.

        Common options: [10, 20, 30]
        Override in subclasses that support timer selection.
        """
        return []

    @property
    def massage_timer_can_turn_off(self) -> bool:
        """Return True when ``set_massage_timer(0)`` sends a real stop or off frame.

        Beds whose timer has only durations override this to False, so the
        timer select offers no "Off" choice.
        """
        return True

    async def set_massage_intensity(self, zone: str, level: int) -> None:
        """Set massage intensity for a specific zone.

        Args:
            zone: Massage zone ("head", "foot", "wave", "lumbar")
            level: Intensity level (0 to massage_intensity_max, 0 = off)

        Raises:
            NotImplementedError: If the bed doesn't support direct intensity control
        """
        raise NotImplementedError("Direct massage intensity control not supported on this bed")

    async def set_massage_timer(self, minutes: int) -> None:
        """Set massage timer duration.

        Args:
            minutes: Timer duration in minutes (0 = off, or a value from massage_timer_options)

        Raises:
            NotImplementedError: If the bed doesn't support timer selection
        """
        raise NotImplementedError("Massage timer selection not supported on this bed")

    async def read_light_state(self) -> tuple[StateUpdate, ...]:
        """Query current light state from the bed when supported.

        Controllers with readable light state override this, update any internal
        caches, and return the light-state updates for the coordinator to publish.
        """
        raise NotImplementedError(
            f"{self.__class__.__name__} does not support readable light state"
        )

    # Light level control (optional - for beds with brightness adjustment)

    @property
    def supports_light_level_control(self) -> bool:
        """Return True if bed supports setting light brightness directly.

        When True, the bed can set specific brightness levels (0-10) rather than
        just toggle. This enables number entity sliders for light level.
        """
        return False

    @property
    def light_level_min(self) -> int:
        """Return the slider minimum; a separate off action may lie below it."""
        return 0

    @property
    def light_level_max(self) -> int:
        """Return maximum light level.

        Most beds use 0-10. Default is 10.
        """
        return 10

    @property
    def light_level_step(self) -> int:
        """Return the slider step, for a bed whose app moves in larger steps."""
        return 1

    async def set_light_level(self, level: int) -> None:
        """Set light brightness level.

        Args:
            level: Brightness level (0 to light_level_max, 0 = off)

        Raises:
            NotImplementedError: If the bed doesn't support light level control
        """
        raise NotImplementedError("Light level control not supported on this bed")

    async def set_light_color(self, rgb_color: tuple[int, int, int]) -> None:
        """Set light RGB color.

        Args:
            rgb_color: RGB tuple with values from 0-255

        Raises:
            NotImplementedError: If the bed doesn't support direct RGB color control
        """
        raise NotImplementedError("Light color control not supported on this bed")

    async def lights_on_rgb(
        self, rgb_color: tuple[int, int, int] | None, level: int | None,
    ) -> None:
        """Apply an RGB turn-on request using current settings for omitted values."""
        raise NotImplementedError("Combined RGB power-on not supported on this bed")

    async def set_light_color_with_level(
        self, rgb_color: tuple[int, int, int], level: int
    ) -> None:
        """Set color and brightness together when brightness is part of the color frame."""
        await self.set_light_color(rgb_color)
        await self.set_light_level(level)

    async def set_light_color_rgbw(
        self,
        rgbw_color: tuple[int, int, int, int],
        intensity: int | None = None,
    ) -> None:
        """Set light RGBW color.

        Args:
            rgbw_color: RGBW tuple with values from 0-255

        Raises:
            NotImplementedError: If the bed doesn't support RGBW light control
        """
        del intensity
        raise NotImplementedError("RGBW light control not supported on this bed")

    # Light timer control (optional - for beds with auto-off timer)

    @property
    def current_light_rgb_color(self) -> tuple[int, int, int] | None:
        """Return the reported RGB light color, when the bed reports one."""
        return None

    @property
    def current_light_rgbw_color(self) -> tuple[int, int, int, int] | None:
        """Return the reported RGBW light color, when the bed reports one."""
        return None

    @property
    def light_intensity(self) -> int | None:
        """Return the reported light intensity, when the bed reports one."""
        return None

    @property
    def supports_light_timer(self) -> bool:
        """Return True if bed supports setting light auto-off timer."""
        return False

    @property
    def light_timer_available_fn(self) -> Callable[[BedController], bool] | None:
        """Return the gate on whether the light timer can be set right now, if any."""
        return None

    @property
    def light_timer_pending(self) -> bool:
        """Return whether light timer support still awaits device discovery."""
        return False

    @property
    def light_auto_off_seconds(self) -> int | None:
        """Return the number of seconds before lights auto-off, or None if no auto-off.

        Some beds have hardware-enforced light timeouts (e.g., Octo lights turn off
        after 5 minutes). This property allows controllers to report this timeout
        so the switch entity can update its assumed state accordingly.

        Returns:
            Number of seconds until lights auto-off, or None if lights stay on
            until manually turned off.
        """
        return None

    def on_light_auto_off(self) -> None:
        """Update controller state after a hardware light timer expires."""
        return None

    @property
    def light_timer_options(self) -> list[str]:
        """Return available light timer options.

        Options should be human-readable strings like "Off", "10 min", "8 hours".
        Override in subclasses that support timer selection.
        """
        return []

    async def set_light_timer(self, timer_option: str) -> None:
        """Set light auto-off timer.

        Args:
            timer_option: One of the options from light_timer_options

        Raises:
            NotImplementedError: If the bed doesn't support light timer
        """
        raise NotImplementedError("Light timer not supported on this bed")

    async def read_bed_presence(self) -> bool | None:
        """Read bed occupancy state for the configured side.

        Returns:
            True if the side is occupied, False if it is not occupied,
            or None if the bed reports an unknown state.
        """
        raise NotImplementedError("Bed presence not supported on this bed")

    async def read_bed_presence_cached(self) -> bool | None:
        """Read bed occupancy with dedup-safe caching for entity polling.

        Default implementation just calls ``read_bed_presence``. Controllers
        that group multiple sides into a single BLE query can override this
        to suppress rapid follow-up polls when several binary sensors share
        the same underlying query.
        """
        return await self.read_bed_presence()

    @property
    def key_names(self) -> KeyNames | None:
        """What the keys of this bed's Richmat remote show, where that is not their usual name.

        It decides only how the buttons, the motors and the massage timer read.
        """
        return None

    @property
    def shown_motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        """``motor_control_specs``, named after the part this remote's keys move."""
        specs = self.motor_control_specs
        return specs if (names := self.key_names) is None else names.motors(specs)

    @property
    def supports_fan_control(self) -> bool:
        """Return True if bed supports fan commands."""
        return False

    @property
    def fan_level_max(self) -> int:
        """Return maximum fan level supported by the bed."""
        return 0

    @property
    def supports_fan_level_control(self) -> bool:
        """Return True if the fan level can be set directly (enables a slider)."""
        return False

    async def set_fan_level(self, level: int) -> None:
        """Set the fan level (0 to fan_level_max, 0 = off).

        Raises:
            NotImplementedError: If the bed doesn't support fan level control
        """
        raise NotImplementedError("Fan level control not supported on this bed")

    async def fan_left_cycle(self) -> None:
        """Cycle the left fan speed.

        Raises:
            NotImplementedError: If the bed doesn't support fan control
        """
        raise NotImplementedError("Fan control not supported on this bed")

    async def fan_right_cycle(self) -> None:
        """Cycle the right fan speed.

        Raises:
            NotImplementedError: If the bed doesn't support fan control
        """
        raise NotImplementedError("Fan control not supported on this bed")

    async def fan_sync_cycle(self) -> None:
        """Cycle both fan speeds in sync.

        Raises:
            NotImplementedError: If the bed doesn't support fan control
        """
        raise NotImplementedError("Fan control not supported on this bed")

    # Movement loops (optional): the bed raises and lowers a section until Stop. The
    # names are older than that reading; the entities' keys follow them.

    @property
    def supports_circulation_massage(self) -> bool:
        """Return True if the bed has whole-bed, head and leg movement loops."""
        return False

    @property
    def supports_hip_circulation_massage(self) -> bool:
        """Return True if the bed\'s fourth loop moves the hip."""
        return self.supports_circulation_massage

    @property
    def supports_lumbar_circulation_massage(self) -> bool:
        """Return True if the bed\'s fourth loop moves the lumbar."""
        return False

    async def massage_circulation_full_body(self) -> None:
        """Start the full body movement loop.

        Raises:
            NotImplementedError: If the bed has no movement loops
        """
        raise NotImplementedError("This bed has no movement loops")

    async def massage_circulation_head(self) -> None:
        """Start the head movement loop.

        Raises:
            NotImplementedError: If the bed has no movement loops
        """
        raise NotImplementedError("This bed has no movement loops")

    async def massage_circulation_leg(self) -> None:
        """Start the leg movement loop.

        Raises:
            NotImplementedError: If the bed has no movement loops
        """
        raise NotImplementedError("This bed has no movement loops")

    async def massage_circulation_hip(self) -> None:
        """Start the hip movement loop.

        Raises:
            NotImplementedError: If the bed has no movement loops
        """
        raise NotImplementedError("This bed has no movement loops")

    async def massage_circulation_lumbar(self) -> None:
        """Start the lumbar movement loop.

        Raises:
            NotImplementedError: If the bed has no movement loops
        """
        raise NotImplementedError("This bed has no movement loops")

    # --- Connection lifecycle ---------------------------------------------
    # The coordinator calls these, in this order, on every connection once the
    # controller exists and ``async_discover_capabilities()`` has run.

    async def async_on_connect(self, session: ControllerSession) -> None:
        """Run protocol startup; the default starts notifications.

        Overrides own their startup order, so they call
        ``session.async_start_notify()`` where their protocol needs it.
        """
        await session.async_start_notify()

    async def async_after_connect(self, session: ControllerSession) -> None:
        """Hydrate connect-time state after background schedules are refreshed."""

    async def async_read_device_info(self, session: ControllerSession) -> bool:
        """Read Device Information the protocol's app reads itself.

        Only called for bed types that defer Device Information until after
        startup. Return False to use the coordinator's generic read.
        """
        return False

    async def async_refresh_auth(self) -> None:
        """Re-authenticate a reused link before a command."""

    @property
    def restore_notifications_after_cancel(self) -> bool:
        """Whether the coordinator may restart notifications within a bounded restore.

        Applies to pairing rollback and to a link a failed disconnect retained.
        A controller whose initialization must drain uncancellable work can
        return False and restore its session in ``async_refresh_auth`` instead.
        """
        return True

    async def async_resume_session(self) -> None:
        """Re-arm authentication and keepalive on a link that stayed connected."""

    async def async_prepare_disconnect(self, client: BleakClient) -> None:
        """Run protocol teardown before intentionally closing this live client."""

    async def reconnect_to_stop(self, client: BleakClient | None) -> BedController:
        """Return a new link's controller after STOP failed on this client.

        A stalled link still says it is connected and would only be reused, so drop it.
        """
        if client is not None and client.is_connected:
            await self._coordinator.async_disconnect(
                "stop_unconfirmed", expected_session=lambda: self.client is client
            )
        if not await self._coordinator.async_ensure_connected(reset_timer=False):
            raise BedNotConnectedError
        controller = self._coordinator.controller
        if controller is None:
            raise BedNotConnectedError
        return controller

    async def stop_keepalive(self) -> None:
        """Stop session-owned keepalive work before the link is released."""

    @property
    def reads_light_state_on_connect(self) -> bool:
        """Whether ``async_on_connect`` already reads readable light state."""
        return False

    @property
    def capability_snapshot_policy(self) -> CapabilitySnapshotPolicy | None:
        """How ``capability_snapshot()`` persists; None keeps it session-only."""
        return None


class ProfileExecution[P: ExecutionProfile | None]:
    """Mixin for a family controller whose execution is its app profile's.

    List it before ``BedController`` so its ``execution`` wins.
    """

    profile: P

    @property
    def execution(self) -> ExecutionCapabilities:
        """Return the app profile's declaration, or the empty default without one."""
        profile = self.profile
        return NO_EXECUTION_CAPABILITIES if profile is None else profile.execution


def controller_as[T](controller: BedController | None, interface: type[T]) -> T | None:
    """Return ``controller`` as a family interface it implements, else None.

    Vendor features live on their family's class, not on ``BedController``,
    so callers look the family up instead of probing for its members.
    """
    return controller if isinstance(controller, interface) else None


def require_controller[T](controller: BedController, interface: type[T]) -> T:
    """Return ``controller`` as ``interface`` for a family's own entity callbacks.

    Any other controller lacks the feature, as the base class's stubs did.
    """
    family = controller_as(controller, interface)
    if family is None:
        raise NotImplementedError(f"{interface.__name__} features are unavailable")
    return family
