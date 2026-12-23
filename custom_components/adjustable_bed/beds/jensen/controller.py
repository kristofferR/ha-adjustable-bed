"""Jensen JMC400 bed controller.

Protocol from the clean-room APK Protocol Audits of ``air.no.jensen.adjustablesleep``
2.0.29 (98) and 2.0.37 (106). Every frame is built by ``codec/jmc.py`` from the
``JENSEN`` profile; see docs/beds/jmc.md for the frame tables and the evidence.

The app treats the four position bytes of a ``0x10`` report as opaque and only
echoes them back in go-to frames. Their byte order and physical scale come from
a JMC400 capture (issue #631): unsigned 16-bit little-endian values, with the
foot value falling as the foot rises.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from enum import IntFlag
from typing import TYPE_CHECKING, Any

from bleak.backends.characteristic import BleakGATTCharacteristic
from bleak.exc import BleakError
from homeassistant.helpers.storage import Store

from ...app_state_store import jensen_memory_store_key
from ...card import CARD_PRESETS
from ...codec import jmc
from ...command_scheduler import Delivery, delivered, note_release_failed
from ...const import CONF_JENSEN_PIN
from ...execution import ExecutionCapabilities
from ...profiles.jmc import JENSEN, JmcProfile
from ...state_keys import (
    FAN_LEVEL,
    LIGHT_LEVEL,
    UNDER_BED_LIGHTS_ON,
    massage_active,
    massage_intensity,
)
from ..base import BedController, require_controller
from ..builder import BuildContext
from ..cancellation import settled
from ..entity_specs import (
    POSITION_UNIT_PERCENT,
    ControllerButtonSpec,
    PositionNumberSpec,
    build_position_number_spec,
)
from ..lifecycle import CapabilitySnapshotPolicy

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator
    from ..lifecycle import ControllerSession

_LOGGER = logging.getLogger(__name__)

# Raw position anchors measured on a JMC400 (issue #631). The app never scales
# positions, so these are hardware calibration rather than app evidence.
HEAD_POS_FLAT = 30000
HEAD_POS_MAX = 30804
FOOT_POS_FLAT = 30000
FOOT_POS_MAX = 29369  # The foot value falls as the foot rises.

_CONFIG_RESPONSE_TIMEOUT = 5.0
_POSITION_RESPONSE_TIMEOUT = 5.0
# Integration safeguards for autonomous moves, not hardware deadlines. The bed
# pushes a report about every 0.5 s while it moves (issue #631).
_MOVEMENT_START_SECONDS = 3.0
_MOVEMENT_STALL_SECONDS = 2.0
_MOVEMENT_FEEDBACK_TIMEOUT_SECONDS = 90.0
# A moving bed can pause its reports for about 2 s (issue #631), so the closing
# read repeats until two replies agree. A full head sweep takes about 20 s, so
# only the movement bound above limits these reads.
_SETTLE_READ_INTERVAL_SECONDS = 1.0
# Report state bytes that do not indicate motion: idle, and the reply to a query.
_IDLE_MOTION_STATES = frozenset({0x00, 0xFF})

# Boxes of this type keep one memory slot on the device; every other box type
# keeps the app's favourites as stored positions.
_DEVICE_MEMORY_BOX_TYPE = 4
_APP_MEMORY_SLOT_COUNT = 4
_MEMORY_STORE_VERSION = 1
# Only this box type lists the app's Comfort favourite.
_COMFORT_BOX_TYPE = 2
# The app waits this long between the writes of a sequence with no own delay.
_APP_SEQUENCE_STEP_MS = 800

_LEVEL_MAX = 10


def _decode_config_field(value: int) -> int:
    """Decode a config byte the way the app does.

    The app prefixes the byte's decimal digits with ``0x`` and parses the
    result, so a report byte of 16 becomes 0x16.
    """
    return int(str(value), 16)


class JensenFeatureFlags(IntFlag):
    """Feature flags decoded from byte 2 of the config report."""

    NONE = 0
    MASSAGE_HEAD = 0x01
    MASSAGE_FOOT = 0x02
    LIGHT = 0x04
    FAN = 0x10
    LIGHT_UNDERBED = 0x40


_LIGHT_FLAGS = JensenFeatureFlags.LIGHT | JensenFeatureFlags.LIGHT_UNDERBED
_MASSAGE_FLAGS = JensenFeatureFlags.MASSAGE_HEAD | JensenFeatureFlags.MASSAGE_FOOT


@dataclass(frozen=True, slots=True)
class _Accessories:
    """What the integration had sent when an app-stored favourite was saved.

    The app keeps the same snapshot with each favourite and replays the levels
    that differ before going to its position. ``None`` is a feature the bed
    lacked when the favourite was saved.
    """

    massage: tuple[int, int, int] | None
    light: int | None
    fan: int | None

    def stored(self) -> dict[str, Any]:
        return {
            "massage": list(self.massage) if self.massage is not None else None,
            "light": self.light,
            "fan": self.fan,
        }

    @classmethod
    def load(cls, value: object) -> _Accessories:
        if not isinstance(value, dict):
            raise TypeError("Jensen favourite accessories are a mapping")
        massage, light, fan = value.get("massage"), value.get("light"), value.get("fan")
        levels: tuple[int, int, int] | None = None
        if massage is not None:
            head, foot, wave = (int(level) for level in massage)
            levels = (head, foot, wave)
        return cls(
            levels,
            int(light) if light is not None else None,
            int(fan) if fan is not None else None,
        )


def _raw_to_percentage(raw: int, flat: int, full: int) -> float:
    """Map a raw position onto 0-100 %, for axes that rise or fall with travel."""
    return max(0.0, min(100.0, (raw - flat) / (full - flat) * 100))


def _percentage_to_raw(percentage: float, flat: int, full: int) -> int:
    """Map 0-100 % onto a raw position."""
    percentage = max(0.0, min(100.0, percentage))
    return round(flat + percentage / 100 * (full - flat))


class JensenController(BedController):
    """Controller for Jensen JMC400 beds."""

    DEFAULT_PIN: str = "3060"

    def __init__(
        self,
        coordinator: AdjustableBedCoordinator,
        pin: str = "",
        capability_snapshot: Mapping[str, Any] | None = None,
    ) -> None:
        """Initialize the Jensen controller.

        ``capability_snapshot`` is the last config report stored for this bed. It
        sets the capabilities until this connection's report arrives, stands in
        when that request goes unanswered, and lets an offline paired side build
        its entities.
        """
        super().__init__(coordinator)
        self.profile: JmcProfile = JENSEN
        self._notify_callback: Callable[[str, float], None] | None = None
        self._features: JensenFeatureFlags = JensenFeatureFlags.NONE
        self._box_type: int | None = None
        self._config_loaded: bool = False
        self._config_received: asyncio.Event | None = None
        self._config_data: bytes | None = None
        self._position_received: asyncio.Event | None = None
        self._position_query_lock = asyncio.Lock()
        # Set by every 0x10 report; movement monitoring waits on it.
        self._position_update = asyncio.Event()
        self._raw_positions: tuple[int, int] | None = None
        self._motion_state: int | None = None
        self._memory_slots: dict[int, tuple[int, int]] = {}
        # Levels saved with each app-stored favourite; legacy slots have none.
        self._memory_accessories: dict[int, _Accessories] = {}
        # The bed does not report massage, light or fan state, so these track
        # what this integration last sent.
        self._massage_levels: dict[str, int] = {"head": 0, "foot": 0, "wave": 0}
        self._publish_massage()
        self._light_level: int = 0
        self._last_light_level: int = _LEVEL_MAX
        self._fan_level: int = 0
        # A running Comfort program makes every command replace it.
        self._program_running = False
        self._write_with_response: bool = False
        self._pin: str = pin if pin else self.DEFAULT_PIN
        # The config report as the bed sent it; None until one has been received.
        self._reported_config: tuple[JensenFeatureFlags, int] | None = None
        if capability_snapshot is not None:
            with contextlib.suppress(KeyError, TypeError, ValueError):
                self._reported_config = (
                    JensenFeatureFlags(int(capability_snapshot["features"])),
                    int(capability_snapshot["box_type"]),
                )
        if self._reported_config is not None:
            self._features, self._box_type = self._reported_config
        _LOGGER.debug("JensenController initialized with PIN: %s", "*" * len(self._pin))

    @property
    def execution(self) -> ExecutionCapabilities:
        """The app refreshes held motion every 300 ms, then sends STOP once (#483)."""
        return ExecutionCapabilities(hold="stream")

    @property
    def commands_share_timer(self) -> bool:
        """While the Comfort program runs, any command ends it, as in the app."""
        return self._program_running

    @property
    def persisted_app_state(self) -> Mapping[str, Any] | None:
        """The levels last sent, which the app keeps with the bed across connections.

        The box reports none of them, and app-stored favourites save and compare them.
        """
        levels = self._massage_levels
        return {
            "massage": [levels["head"], levels["foot"], levels["wave"]],
            "light": self._light_level,
            "last_light": self._last_light_level,
            "fan": self._fan_level,
        }

    def restore_persisted_app_state(self, state: Mapping[str, Any]) -> None:
        if not state:
            return
        try:
            head, foot, wave = (int(level) for level in state["massage"])
            light, last_light, fan = int(state["light"]), int(state["last_light"]), int(state["fan"])
        except KeyError as err:
            raise ValueError(f"Stored Jensen levels lack {err}") from err
        if not all(0 <= level <= _LEVEL_MAX for level in (head, foot, wave, light, last_light, fan)):
            raise ValueError("Jensen levels are 0-10")
        self._massage_levels = {"head": head, "foot": foot, "wave": wave}
        self._light_level, self._last_light_level, self._fan_level = light, last_light, fan
        self._publish_massage()
        self.forward_controller_state_updates(
            LIGHT_LEVEL(light), UNDER_BED_LIGHTS_ON(light > 0), FAN_LEVEL(fan)
        )

    async def async_after_connect(self, session: ControllerSession) -> None:
        """Read the config report and persist it when it changed."""
        await self.query_config()
        session.persist_capability_snapshot()

    async def async_refresh_auth(self) -> None:
        # Jensen can require a fresh PIN unlock even on a reused BLE connection.
        _LOGGER.debug("Refreshing Jensen PIN unlock before command on %s", self._coordinator.address)
        await self.send_pin()

    async def async_resume_session(self) -> None:
        await self.send_pin()

    @property
    def capability_snapshot_policy(self) -> CapabilitySnapshotPolicy:
        # Entities built from a missing or older report (a config timeout at
        # setup) are rebuilt by a reload deferred until the link is released,
        # so the command that opened this connection still runs.
        return CapabilitySnapshotPolicy(deferred_reload=True)

    def capability_snapshot(self) -> dict[str, Any] | None:
        """Return the bed-reported features and box type, once known."""
        if self._reported_config is None:
            return None
        features, box_type = self._reported_config
        return {"features": int(features), "box_type": box_type}

    @property
    def control_characteristic_uuid(self) -> str:
        """Return the UUID of the control characteristic."""
        return jmc.CHAR_UUID

    @property
    def requires_notification_channel(self) -> bool:
        """Jensen uses notifications for config reads and PIN-gated handshakes."""
        return True

    def _format_command_trace_payload(self, command: bytes) -> dict[str, object] | None:
        """Redact the PIN frame from logs and support bundles."""
        if command[:1] == bytes((jmc.PIN,)):
            return {"hex": "**REDACTED**", "length": len(command), "ascii_preview": None}
        return super()._format_command_trace_payload(command)

    def _build_pin_unlock_command(self) -> bytes:
        """Build the PIN frame, falling back to the default for an invalid PIN."""
        sanitized = "".join(c for c in self._pin.strip() if c.isdigit())
        if not sanitized:
            _LOGGER.warning("Invalid Jensen PIN configured, using default '%s'", self.DEFAULT_PIN)
            sanitized = self.DEFAULT_PIN
        return jmc.pin(sanitized.ljust(4, "0")[:4])

    async def send_pin(self) -> None:
        """Send the PIN frame that authorizes Jensen commands."""
        if self.client is None or not self.client.is_connected:
            _LOGGER.warning("Cannot send Jensen PIN unlock command: not connected")
            return

        try:
            await self._write_gatt_with_retry(
                jmc.CHAR_UUID,
                self._build_pin_unlock_command(),
                response=self._write_with_response,
                # The PIN only unlocks the link for the command.
                track_command_write=False,
            )
        except (ValueError, BleakError) as err:
            _LOGGER.warning("Failed to send Jensen PIN unlock command: %s", err)

    # Capabilities
    @property
    def supports_preset_flat(self) -> bool:
        """Return True - Jensen beds have a dedicated flat command."""
        return True

    @property
    def uses_device_memory(self) -> bool:
        """Return True when the box stores its memory slot on the device."""
        return self._box_type == _DEVICE_MEMORY_BOX_TYPE

    @property
    def supports_memory_presets(self) -> bool:
        """Return True - device and app-stored memories can both be recalled."""
        return True

    @property
    def memory_slot_count(self) -> int:
        """Return the box's memory slots: one on the device, else four app-stored."""
        return 1 if self.uses_device_memory else _APP_MEMORY_SLOT_COUNT

    @property
    def supports_memory_programming(self) -> bool:
        """Return True - both memory kinds can be programmed."""
        return True

    @property
    def supports_simultaneous_movement(self) -> bool:
        """Return True - one motion frame can drive back and legs together."""
        return True

    @property
    def simultaneous_movement_axes(self) -> tuple[str, ...]:
        """Return the two sections a combined motion frame can drive."""
        return ("back", "legs")

    @property
    def supports_lights(self) -> bool:
        """Return True if the config report lists any light."""
        return bool(self._features & _LIGHT_FLAGS)

    @property
    def supports_discrete_light_control(self) -> bool:
        """Return True if bed has discrete on/off light commands."""
        return self.supports_lights

    @property
    def supports_light_level_control(self) -> bool:
        """Return True if the light level can be set directly."""
        return self.supports_lights

    @property
    def light_level_max(self) -> int:
        """Return the maximum light level."""
        return _LEVEL_MAX

    @property
    def has_massage(self) -> bool:
        """Return True if bed has any massage motor (determined dynamically)."""
        return bool(self._features & _MASSAGE_FLAGS)

    @property
    def has_massage_head(self) -> bool:
        """Return True if bed has head massage motor."""
        return bool(self._features & JensenFeatureFlags.MASSAGE_HEAD)

    @property
    def has_massage_foot(self) -> bool:
        """Return True if bed has foot massage motor."""
        return bool(self._features & JensenFeatureFlags.MASSAGE_FOOT)

    @property
    def has_fan(self) -> bool:
        """Return True if bed has fan (determined dynamically)."""
        return bool(self._features & JensenFeatureFlags.FAN)

    @property
    def supports_fan_level_control(self) -> bool:
        """Return True if the fan level can be set directly."""
        return self.has_fan

    @property
    def fan_level_max(self) -> int:
        """Return the maximum fan level."""
        return _LEVEL_MAX if self.has_fan else 0

    @property
    def supports_direct_position_control(self) -> bool:
        """Return True - Jensen beds accept absolute go-to frames."""
        return True

    @property
    def position_number_specs(self) -> tuple[PositionNumberSpec, ...]:
        """Expose back and legs as percentage sliders."""
        return (
            build_position_number_spec("back", max_value=100.0, unit=POSITION_UNIT_PERCENT),
            build_position_number_spec("legs", max_value=100.0, unit=POSITION_UNIT_PERCENT),
        )

    @property
    def supports_massage_intensity_control(self) -> bool:
        """Return True when any massage zone is present."""
        return self.has_massage

    @property
    def massage_intensity_zones(self) -> list[str]:
        """Return the massage zones with direct level control."""
        zones: list[str] = []
        if self.has_massage_head:
            zones.append("head")
        if self.has_massage_foot:
            zones.append("foot")
        if zones:
            zones.append("wave")
        return zones

    @property
    def massage_intensity_max(self) -> int:
        """Return maximum massage intensity level (0-10 scale)."""
        return _LEVEL_MAX

    async def async_discover_capabilities(self) -> None:
        """Load the app-stored memory positions saved for this bed."""
        stored = await self._memory_store().async_load()
        self._memory_slots = {}
        self._memory_accessories = {}
        for slot, values in (stored if isinstance(stored, dict) else {}).items():
            try:
                self._memory_slots[int(slot)] = (int(values[0]), int(values[1]))
            except (IndexError, TypeError, ValueError):
                _LOGGER.warning("Ignoring unreadable Jensen memory slot %r: %r", slot, values)
                continue
            # A third entry holds the saved accessory levels; older slots have none.
            if len(values) > 2:
                try:
                    self._memory_accessories[int(slot)] = _Accessories.load(values[2])
                except (IndexError, TypeError, ValueError):
                    _LOGGER.warning("Ignoring unreadable Jensen favourite levels %r", values[2])

    def _memory_store(self) -> Store[dict[str, list[Any]]]:
        # One file per bed, so the two sides of a pair never overwrite each other.
        return Store(
            self._coordinator.hass,
            _MEMORY_STORE_VERSION,
            jensen_memory_store_key(self._coordinator.address),
        )

    async def _save_memory_slots(self) -> None:
        await self._memory_store().async_save({
            str(slot): [
                *values,
                *((accessories.stored(),) if (accessories := self._memory_accessories.get(slot)) else ()),
            ]
            for slot, values in self._memory_slots.items()
        })

    def _use_stored_config(self, fallback: JensenFeatureFlags) -> None:
        """Keep the last reported config when this connection's report is missing."""
        if self._reported_config is not None:
            _LOGGER.info("Using the stored Jensen config")
            self._features, self._box_type = self._reported_config
        else:
            _LOGGER.warning("No stored Jensen config, assuming features %s", fallback)
            self._features = fallback

    async def query_config(self) -> None:
        """Read the bed's feature flags and box type after connection."""
        if self._config_loaded:
            _LOGGER.debug("Jensen config already loaded, skipping query")
            return

        if self.client is None or not self.client.is_connected:
            _LOGGER.warning("Cannot query config: not connected")
            return

        _LOGGER.debug("Querying Jensen bed configuration...")
        self._config_received = asyncio.Event()
        self._config_data = None

        try:
            await self._write_gatt_with_retry(
                jmc.CHAR_UUID,
                jmc.CONFIG_REQUEST,
                response=self._write_with_response,
            )

            try:
                await asyncio.wait_for(
                    self._config_received.wait(),
                    timeout=_CONFIG_RESPONSE_TIMEOUT,
                )
            except TimeoutError:
                _LOGGER.warning("Timeout waiting for Jensen config response")
                self._use_stored_config(_MASSAGE_FLAGS | _LIGHT_FLAGS | JensenFeatureFlags.FAN)
                return

            data = self._config_data
            if data is not None and len(data) >= 5:
                self._features = JensenFeatureFlags(_decode_config_field(data[2]))
                self._box_type = _decode_config_field(data[4])
                self._reported_config = (self._features, self._box_type)
                _LOGGER.info(
                    "Jensen bed features: %s, box type %d (raw: %s)",
                    self._features,
                    self._box_type,
                    data.hex(),
                )
            else:
                # The notification callback sets _config_data while the query waits.
                _LOGGER.warning(
                    "Unusable Jensen config response: %s",
                    data.hex() if data else None,  # ty: ignore[redundant-condition]
                )
                self._use_stored_config(JensenFeatureFlags.NONE)

        except BleakError as err:
            _LOGGER.warning("Failed to query config: %s", err)
            self._use_stored_config(JensenFeatureFlags.NONE)
        finally:
            self._config_loaded = True
            self._config_received = None
            self._config_data = None

    def _handle_notification(self, _sender: BleakGATTCharacteristic, data: bytearray) -> None:
        """Handle a report from the bed.

        Position report: [0x10, motion state, head u16 LE, foot u16 LE].
        """
        self.forward_raw_notification(jmc.CHAR_UUID, bytes(data))

        if not data:
            return
        opcode = data[0]

        if (report := jmc.position_report(data)) is not None:
            head_raw, foot_raw = jmc.head_foot(report.position)
            self._raw_positions = (head_raw, foot_raw)
            self._motion_state = report.state
            _LOGGER.debug(
                "Jensen position report: state=0x%02X head_raw=%d foot_raw=%d",
                report.state,
                head_raw,
                foot_raw,
            )

            self._position_update.set()
            if self._position_received is not None:
                self._position_received.set()

            if self._notify_callback:
                self._notify_callback(
                    "back", _raw_to_percentage(head_raw, HEAD_POS_FLAT, HEAD_POS_MAX)
                )
                self._notify_callback(
                    "legs", _raw_to_percentage(foot_raw, FOOT_POS_FLAT, FOOT_POS_MAX)
                )

        elif opcode == jmc.CONFIG:
            _LOGGER.debug("Jensen config notification: %s", data.hex())
            if self._config_received is not None:
                self._config_data = bytes(data)
                self._config_received.set()

        elif opcode == jmc.PIN and len(data) >= 2:
            # The app reads byte 1 as hex text; only 1 means unlocked.
            if _decode_config_field(data[1]) != 1:
                _LOGGER.warning(
                    "Jensen bed at %s rejected the configured PIN; check the Jensen PIN option",
                    self._coordinator.address,
                )

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        """Subscribe to reports, unlock with the PIN and warm up command acceptance.

        This must run even when angle sensing is disabled, because the PIN and
        config handshake depend on the notification channel.
        """
        self._notify_callback = callback

        if self.client is None or not self.client.is_connected:
            _LOGGER.warning("Cannot start Jensen notifications: not connected")
            return

        if self.client.services:
            for service in self.client.services:
                if str(service.uuid).lower() != jmc.SERVICE_UUID.lower():
                    continue
                for char in service.characteristics:
                    if str(char.uuid).lower() != jmc.CHAR_UUID.lower():
                        continue
                    props = {prop.lower() for prop in char.properties}
                    # The app writes without response; use a response only
                    # when the characteristic cannot do otherwise.
                    self._write_with_response = (
                        "write-without-response" not in props and "write" in props
                    )
                    _LOGGER.info(
                        "Jensen characteristic %s properties %s, write %s",
                        char.uuid,
                        char.properties,
                        "with response" if self._write_with_response else "without response",
                    )

        try:
            async with self._ble_lock:
                await self.client.start_notify(jmc.CHAR_UUID, self._handle_notification)
            _LOGGER.info("Started position notifications for Jensen bed")

            await self.send_pin()

            # Some beds ignore the first flat preset after reconnect unless they
            # have already seen a 0x10 frame (issue #217). Wait for the reply so
            # it cannot satisfy a later position read.
            try:
                await self.read_positions()
            except TimeoutError:
                _LOGGER.warning("Timeout waiting for Jensen warm-up position response, continuing")

        except (BleakError, ConnectionError) as err:
            _LOGGER.warning("Failed to start Jensen notifications: %s", err)
            self.log_discovered_services(level=logging.INFO)

    async def stop_notify(self) -> None:
        """Stop listening for position notifications."""
        if self.client is None or not self.client.is_connected:
            return

        try:
            async with self._ble_lock:
                await self.client.stop_notify(jmc.CHAR_UUID)
            _LOGGER.debug("Stopped Jensen position notifications")
        except BleakError:
            pass

    async def _send_position_query(self) -> bool:
        """Send READ_POSITION and report whether the write succeeded."""
        if self.client is None or not self.client.is_connected:
            _LOGGER.debug("Cannot read positions: not connected")
            return False

        try:
            await self._write_gatt_with_retry(
                jmc.CHAR_UUID,
                jmc.command(jmc.POSITION_QUERY),
                cancel_event=asyncio.Event(),
                response=self._write_with_response,
            )
            _LOGGER.debug("Sent READ_POSITION command to Jensen bed")
            return True
        except (BleakError, ConnectionError) as err:
            _LOGGER.warning("Failed to send READ_POSITION command: %s", err)
            return False

    async def read_positions(self, motor_count: int = 2) -> None:
        """Read current positions via the asynchronous report that answers a query."""
        del motor_count  # Jensen always reports both motors
        async with self._position_query_lock:
            position_received = asyncio.Event()
            self._position_received = position_received
            try:
                if not await self._send_position_query():
                    raise ConnectionError("Failed to send Jensen position query")
                async with asyncio.timeout(_POSITION_RESPONSE_TIMEOUT):
                    await position_received.wait()
            finally:
                if self._position_received is position_received:
                    self._position_received = None

    async def _wait_for_position_update(self, timeout: float, cancel_event: asyncio.Event) -> bool:
        """Return whether a new position report arrives before ``timeout``."""
        self._position_update.clear()
        update = asyncio.ensure_future(self._position_update.wait())
        cancelled = asyncio.ensure_future(cancel_event.wait())
        try:
            await asyncio.wait(
                (update, cancelled), timeout=timeout, return_when=asyncio.FIRST_COMPLETED
            )
        finally:
            update.cancel()
            cancelled.cancel()
        if cancel_event.is_set():
            raise asyncio.CancelledError
        return self._position_update.is_set()

    async def _monitor_movement(self) -> None:
        """Hold the command until reports show the bed has stopped moving.

        The bed moves autonomously after a single preset or go-to frame, so an
        acknowledged write says nothing about completion. Motion is a report
        with a moving state or a changed position; it has ended once reports
        stop, or once an idle report repeats the last position.
        """
        if self._coordinator.disable_angle_sensing:
            return
        cancel_event = self._coordinator.cancel_command
        loop = asyncio.get_running_loop()
        start_deadline = loop.time() + _MOVEMENT_START_SECONDS
        moving = False
        last_positions = self._raw_positions
        try:
            async with asyncio.timeout(_MOVEMENT_FEEDBACK_TIMEOUT_SECONDS):
                while True:
                    wait = (
                        _MOVEMENT_STALL_SECONDS
                        if moving
                        else max(0.0, start_deadline - loop.time())
                    )
                    if not await self._wait_for_position_update(wait, cancel_event):
                        break
                    changed = self._raw_positions != last_positions
                    last_positions = self._raw_positions
                    idle = self._motion_state in _IDLE_MOTION_STATES
                    if changed or not idle:
                        moving = True
                    elif moving:
                        break
                await self._read_settled_positions(cancel_event)
        except TimeoutError:
            _LOGGER.warning(
                "Jensen bed at %s still reported movement after %.0f s; stopping it",
                self._coordinator.address,
                _MOVEMENT_FEEDBACK_TIMEOUT_SECONDS,
            )
            await settled(self._send_stop())

    async def _read_settled_positions(self, cancel_event: asyncio.Event) -> None:
        """Query positions until two consecutive replies agree.

        Silence does not prove the move ended: the bed can go quiet while it
        still travels. Queries do not interrupt an autonomous move (#631). The
        caller's movement bound limits how long a still-changing bed is read.
        """
        previous: tuple[int, int] | None = None
        while True:
            try:
                await self.read_positions()
            except (TimeoutError, ConnectionError, BleakError) as err:
                _LOGGER.debug("Jensen final position read failed: %s", err)
                return
            if self._raw_positions == previous:
                return
            previous = self._raw_positions
            try:
                await asyncio.wait_for(cancel_event.wait(), _SETTLE_READ_INTERVAL_SECONDS)
            except TimeoutError:
                continue
            raise asyncio.CancelledError

    async def _run_monitored(self, command: bytes, repeat_count: int = 1) -> None:
        """Send an autonomous-move frame and follow the move to completion.

        If the move is cancelled, replaced or fails, STOP is sent while this
        command still owns the connection.
        """
        try:
            await self.write_command(
                command,
                repeat_count=repeat_count,
                repeat_delay_ms=self._coordinator.motor_pulse_delay_ms,
            )
            await self._monitor_movement()
        except BaseException:
            try:
                await settled(self._send_stop())
            except (BleakError, ConnectionError) as err:
                note_release_failed(err)
                _LOGGER.debug("Failed to send Jensen STOP after an interrupted move")
            raise

    async def _send_stop(self) -> None:
        await self.write_command(jmc.command(jmc.STOP), cancel_event=asyncio.Event())

    def motor_pulse_settings(self) -> tuple[int, int]:
        """A renewable hold refreshes at the app's 300 ms; finite pulses keep the entry's."""
        if (count := self.leased_hold_refreshes(300)) is not None:
            return count, 300
        return super().motor_pulse_settings()

    async def _move_with_stop(self, command: bytes, duration_ms: int | None = None) -> None:
        """Repeat a held-motion frame, then always send STOP."""
        pulse_count, pulse_delay = self.motor_pulse_settings()
        if duration_ms is not None:
            pulse_count = self.timed_move_repeat_count(duration_ms, pulse_delay)
        async with self.releasing(lambda: self._send_stop()):
            await self.write_command(
                command,
                repeat_count=pulse_count,
                repeat_delay_ms=pulse_delay,
            )

    # Motor control methods
    async def move_head_up(self) -> None:
        """Move head up."""
        await self._move_with_stop(jmc.motion(True, None))

    async def move_head_down(self) -> None:
        """Move head down."""
        await self._move_with_stop(jmc.motion(False, None))

    async def move_head_stop(self) -> None:
        """Stop head motor."""
        await self._send_stop()

    async def move_back_up(self) -> None:
        """Move back up (same as head for Jensen)."""
        await self.move_head_up()

    async def move_back_down(self) -> None:
        """Move back down (same as head for Jensen)."""
        await self.move_head_down()

    async def move_back_stop(self) -> None:
        """Stop back motor (same as head for Jensen)."""
        await self._send_stop()

    async def move_legs_up(self) -> None:
        """Move legs/feet up."""
        await self._move_with_stop(jmc.motion(None, True))

    async def move_legs_down(self) -> None:
        """Move legs/feet down."""
        await self._move_with_stop(jmc.motion(None, False))

    async def move_legs_stop(self) -> None:
        """Stop legs motor."""
        await self._send_stop()

    async def move_feet_up(self) -> None:
        """Move feet up (same as legs for Jensen)."""
        await self.move_legs_up()

    async def move_feet_down(self) -> None:
        """Move feet down (same as legs for Jensen)."""
        await self.move_legs_down()

    async def move_feet_stop(self) -> None:
        """Stop feet motor."""
        await self._send_stop()

    async def stop_all(self) -> None:
        """Stop all motors."""
        await self._send_stop()

    async def move_simultaneously(
        self,
        first_axis: str,
        first_up: bool,
        second_axis: str,
        second_up: bool,
        duration_ms: int | None = None,
    ) -> None:
        """Drive back and legs with one combined motion frame."""
        directions = {first_axis: first_up, second_axis: second_up}
        if set(directions) != set(self.simultaneous_movement_axes):
            raise ValueError("Jensen beds combine only the back and legs sections")
        await self._move_with_stop(
            jmc.motion(directions["back"], directions["legs"]),
            duration_ms,
        )

    # Presets
    async def preset_flat(self) -> None:
        """Go to flat and follow the move to completion."""
        # A short burst keeps flat reliable on beds that drop the first frame.
        await self._run_monitored(
            jmc.command(jmc.FLAT),
            repeat_count=max(2, self._coordinator.motor_pulse_count),
        )

    async def preset_memory(self, memory_num: int) -> None:
        """Recall a device memory slot or an app-stored position."""
        if self.uses_device_memory:
            if memory_num != 1:
                raise ValueError("This Jensen bed has one memory slot")
            await self._run_monitored(jmc.command(jmc.MEMORY_RECALL))
            return
        positions = self._memory_slots.get(memory_num)
        if positions is None:
            raise ValueError(f"Jensen memory slot {memory_num} has not been saved yet")
        # As the app does, first replay each saved level that differs from what
        # was last sent, one write every 800 ms, then go to the position.
        for step in self._accessory_replay(self._memory_accessories.get(memory_num)):
            await step()
            await self._sequence_pause(_APP_SEQUENCE_STEP_MS)
        await self._run_monitored(jmc.goto(jmc.position(*positions)))

    def _accessory_replay(
        self, saved: _Accessories | None
    ) -> list[Callable[[], Awaitable[None]]]:
        steps: list[Callable[[], Awaitable[None]]] = []
        if saved is None:
            return steps
        current = self._massage_levels
        if (
            saved.massage is not None
            and self.has_massage
            and saved.massage != (current["head"], current["foot"], current["wave"])
        ):
            head, foot, wave = saved.massage
            steps.append(lambda: self._send_massage(head=head, foot=foot, wave=wave))
        if saved.fan is not None and self.has_fan and saved.fan != self._fan_level:
            fan = saved.fan
            steps.append(lambda: self.set_fan_level(fan))
        if saved.light is not None and self.supports_lights and saved.light != self._light_level:
            light = saved.light
            steps.append(lambda: self.set_light_level(light))
        return steps

    async def _sequence_pause(self, delay_ms: int) -> None:
        """Wait between a sequence's writes; a new command ends the sequence."""
        try:
            await asyncio.wait_for(self._coordinator.cancel_command.wait(), delay_ms / 1000)
        except TimeoutError:
            return
        raise asyncio.CancelledError

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        if self._box_type != _COMFORT_BOX_TYPE or not self.profile.comfort:
            return ()
        return (
            ControllerButtonSpec(
                "jensen_comfort_program",
                "Comfort program",
                lambda c: require_controller(c, JensenController).run_comfort_program(),
                icon="mdi:sofa-single-outline",
                translation_key="jensen_comfort_program",
                card=CARD_PRESETS,
                invalidates_position=True,
            ),
        )

    async def run_comfort_program(self) -> None:
        """Run the app's box type 2 Comfort favourite and follow its final flat.

        The app writes its frames on a fixed schedule and ends them when another
        command starts. Its moves are autonomous, so an interrupted program sends
        STOP as every other interrupted move does.
        """
        if self._box_type != _COMFORT_BOX_TYPE or not self.profile.comfort:
            raise self.not_supported("the Comfort program")
        self._program_running = True
        try:
            for delay_ms, frame in self.profile.comfort:
                if delay_ms:
                    await self._sequence_pause(delay_ms)
                if self._coordinator.cancel_command.is_set():
                    raise asyncio.CancelledError

                def show(delivery: Delivery, frame: bytes = frame) -> None:
                    # Only a delivered frame changes the levels favourites save.
                    if delivery is Delivery.SENT:
                        self._publish_program_frame(frame)

                with delivered(show):
                    await self.write_command(frame)
            await self._monitor_movement()
        except BaseException:
            # Commands that arrive during the STOP keep their normal queueing.
            self._program_running = False
            try:
                await settled(self._send_stop())
            except (BleakError, ConnectionError) as err:
                note_release_failed(err)
                _LOGGER.debug("Failed to send Jensen STOP after an interrupted program")
            raise
        finally:
            self._program_running = False

    def _publish_program_frame(self, frame: bytes) -> None:
        """Show the massage and light levels a program frame sent."""
        if frame[0] == jmc.MASSAGE:
            self._massage_levels = dict(zip(("head", "foot", "wave"), frame[1:4], strict=True))
            self._publish_massage()
        elif frame[0] == jmc.LIGHT:
            level = frame[2]
            self._light_level = level
            if level:
                self._last_light_level = level
            self.forward_controller_state_updates(LIGHT_LEVEL(level), UNDER_BED_LIGHTS_ON(level > 0))

    async def program_memory(self, memory_num: int) -> None:
        """Save the current position to a device slot or an app-stored slot."""
        if self.uses_device_memory:
            if memory_num != 1:
                raise ValueError("This Jensen bed has one memory slot")
            await self.write_command(jmc.command(jmc.MEMORY_SAVE))
            return
        if not 1 <= memory_num <= _APP_MEMORY_SLOT_COUNT:
            raise ValueError(f"Jensen memory slots are 1-{_APP_MEMORY_SLOT_COUNT}")
        await self.read_positions()
        assert self._raw_positions is not None  # set by the report read_positions waited for
        self._memory_slots[memory_num] = self._raw_positions
        levels = self._massage_levels
        self._memory_accessories[memory_num] = _Accessories(
            (levels["head"], levels["foot"], levels["wave"]) if self.has_massage else None,
            self._light_level if self.supports_lights else None,
            self._fan_level if self.has_fan else None,
        )
        await self._save_memory_slots()
        _LOGGER.info(
            "Saved Jensen memory slot %d: head_raw=%d foot_raw=%d",
            memory_num,
            *self._raw_positions,
        )

    # Lights
    async def set_light_level(self, level: int) -> None:
        """Set the light level (0 turns it off)."""
        if not self.supports_lights:
            raise NotImplementedError("This Jensen bed does not have lights")
        level = max(0, min(_LEVEL_MAX, level))
        tail = self.profile.light_on if level else self.profile.light_off
        await self.write_command(jmc.light(level, tail))
        self._light_level = level
        if level:
            self._last_light_level = level
        self.forward_controller_state_updates(LIGHT_LEVEL(level), UNDER_BED_LIGHTS_ON(level > 0))

    async def lights_on(self) -> None:
        """Turn the light on at its last level."""
        await self.set_light_level(self._last_light_level)

    async def lights_off(self) -> None:
        """Turn the light off."""
        await self.set_light_level(0)

    async def lights_toggle(self) -> None:
        """Toggle the light."""
        await (self.lights_off() if self._light_level else self.lights_on())

    # Fan
    async def set_fan_level(self, level: int) -> None:
        """Set the fan level (0 turns it off)."""
        if not self.has_fan or self.profile.fan is None:
            raise NotImplementedError("This Jensen bed does not have a fan")
        level = max(0, min(_LEVEL_MAX, level))
        await self.write_command(jmc.fan(level, self.profile.fan))
        self._fan_level = level
        self.forward_controller_state_updates(FAN_LEVEL(level))

    # Massage
    async def _send_massage(self, **levels: int) -> None:
        updated = {**self._massage_levels, **levels}
        await self.write_command(jmc.massage(updated["head"], updated["foot"], updated["wave"]))
        self._massage_levels = updated
        self._publish_massage()

    async def massage_off(self) -> None:
        """Turn off all massage."""
        await self.write_command(jmc.massage(0, 0, 0))
        self._massage_levels = {"head": 0, "foot": 0, "wave": 0}
        self._publish_massage()

    def _publish_massage(self) -> None:
        levels = self._massage_levels
        self.forward_controller_state_updates(
            *(massage_intensity(zone)(levels[zone]) for zone in ("head", "foot", "wave")),
            massage_active("head")(levels["head"] > 0),
            massage_active("foot")(levels["foot"] > 0),
        )

    async def _toggle_zone(self, zone: str) -> None:
        await self._send_massage(**{zone: 0 if self._massage_levels[zone] else 5})

    async def massage_head_toggle(self) -> None:
        """Toggle head massage."""
        if not self.has_massage_head:
            raise NotImplementedError("This Jensen bed does not have head massage")
        await self._toggle_zone("head")

    async def massage_foot_toggle(self) -> None:
        """Toggle foot massage."""
        if not self.has_massage_foot:
            raise NotImplementedError("This Jensen bed does not have foot massage")
        await self._toggle_zone("foot")

    async def massage_toggle(self) -> None:
        """Toggle all massage."""
        if not self.has_massage:
            raise NotImplementedError("This Jensen bed does not have massage")
        if self._massage_levels["head"] or self._massage_levels["foot"]:
            await self.massage_off()
            return
        await self._send_massage(
            head=5 if self.has_massage_head else 0,
            foot=5 if self.has_massage_foot else 0,
        )

    async def set_massage_intensity(self, zone: str, level: int) -> None:
        """Set one massage zone's level (0-10, 0 = off)."""
        if zone not in self._massage_levels:
            raise ValueError(f"Unknown Jensen massage zone: {zone}")
        await self._send_massage(**{zone: max(0, min(_LEVEL_MAX, level))})

    # Direct position control
    def angle_to_native_position(self, motor: str, angle: float) -> int:
        """Jensen targets are percentages, so the value passes through."""
        del motor
        return int(angle)

    async def set_motor_position(self, motor: str, position: int) -> None:
        """Move one section to a percentage, keeping the other where it is."""
        if motor not in ("head", "back", "legs", "feet"):
            raise ValueError(f"Unknown Jensen motor: {motor}")
        if self._raw_positions is None:
            await self.read_positions()
        assert self._raw_positions is not None  # set by the report read_positions waited for
        head_raw, foot_raw = self._raw_positions
        if motor in ("head", "back"):
            head_raw = _percentage_to_raw(position, HEAD_POS_FLAT, HEAD_POS_MAX)
        else:
            foot_raw = _percentage_to_raw(position, FOOT_POS_FLAT, FOOT_POS_MAX)
        await self._run_monitored(jmc.goto(jmc.position(head_raw, foot_raw)))


async def build_controller(ctx: BuildContext) -> JensenController:
    """Build the controller with the stored PIN and config report."""
    return JensenController(
        ctx.coordinator,
        pin=ctx.data.get(CONF_JENSEN_PIN, ""),
        capability_snapshot=ctx.stored_capabilities("jensen"),
    )
