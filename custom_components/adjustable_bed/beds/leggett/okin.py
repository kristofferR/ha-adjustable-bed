"""Leggett & Platt Okin variant bed controller implementation.

Reverse engineering by MarcusW and Richard Hopton (smartbed-mqtt).

This controller handles Leggett & Platt beds using the Okin binary protocol.

Commands are 32-bit Okin N-frames (``codec/okin_nframe.py``): the plain 6-byte
frame when the revision selector characteristic exists (R1), otherwise the
8-byte envelope (R0). Command words and timing are the selected app's profile
(``LEGGETT_PROFILES``). No position feedback; pairing is handled by the
coordinator. Detection uses device names ("leggett", "l&p", "lp bed") to tell
these beds from Okimat and Nectar beds on the same service UUID.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncGenerator, Callable
from enum import Enum
from typing import TYPE_CHECKING, Any, Final, cast

from bleak.exc import BleakError
from homeassistant.util import dt as dt_util

from ...alarm import AlarmCapability, AlarmError, AlarmRequest
from ...codec.okin_nframe import (
    REVISION_SELECTOR_UUID,
    SERVICE_UUID,
    SETTINGS_INIT,
    SETTINGS_NOTIFY_UUID,
    SETTINGS_WRITE_UUID,
    STATUS_UUID,
    WRITE_UUID,
    frame,
    gateway_frame,
    parse_receipt,
    parse_status,
)
from ...command_scheduler import note_release_failed
from ...const import CONF_LEGGETT_APP_PROFILE, DEVICE_INFO_READ_TIMEOUT, LEGGETT_APP_DEFAULT_PROFILE
from ...controller_state import StateKey
from ...errors import BedNotConnectedError, failed
from ...profiles.okin_nframe import (
    LEGGETT_POSITION_HOLD_MS,
    LEGGETT_PROFILES,
    LEGGETT_REFRESH_MS,
    LEGGETT_STORE_HOLD_MS,
    LP_CONTROL_STORE_INTERVAL_MS,
    LP_CONTROL_STORE_REPEATS,
    LP_CONTROL_STORE_SETTLE_S,
    USERIES_SLEEP_MINUTES,
    LeggettKey,
    OkinNFrameProfile,
    leggett_alarm,
    leggett_sleep_timer,
)
from ...state_keys import UNDER_BED_LIGHTS_ON
from ..base import ProfileExecution
from ..builder import BuildContext
from ..catalog_buttons import confirmed_memory_button
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerStateBinarySensorSpec,
    ControllerStateSensorSpec,
    MotorControlSpec,
)
from ..running_position import RunningPosition

if TYPE_CHECKING:
    from bleak import BleakClient

    from ...command_scheduler import StreamMember
    from ...coordinator import AdjustableBedCoordinator

_LOGGER = logging.getLogger(__name__)

# CU170 hardware observations in issue #368, distinct from the app's UI masks.
CU170_LIGHT_MASK = 0x00020000
CU170_ALARM_MASK = 0x00400000
CU170_SLEEP_MASK = 0x00800000
# Integration response timeout, not a firmware timing requirement.
LIGHT_STATE_TIMEOUT_S = 3.0


LED_MASK: Final = StateKey[int]("leggett_led_mask")
STATUS: Final = StateKey[int | None]("leggett_status")
ALARM_INDICATOR: Final = StateKey[bool]("leggett_alarm_indicator")
SLEEP_TIMER_INDICATOR: Final = StateKey[bool]("leggett_sleep_timer_indicator")


class MotorDirection(Enum):
    """Direction for motor movement."""

    UP = "up"
    DOWN = "down"
    STOP = "stop"


_POSITION_KEYS: Final = ("flat", "memory_1", "memory_2", "memory_3", "memory_4", "anti_snore")


class LeggettOkinController(ProfileExecution[OkinNFrameProfile], RunningPosition):
    """Controller for Leggett & Platt beds using Okin protocol.

    These beds use the binary Okin protocol and require BLE pairing.
    They support motor control, presets, massage, and under-bed lighting.
    """

    # CU170 hardware accepts unconfirmed writes. Waiting for a response and then
    # sleeping the configured interval pushes the stream beyond its 217-218 ms
    # motion watchdog on ESPHome proxies.
    _write_with_response = False

    def __init__(
        self, coordinator: AdjustableBedCoordinator, app_profile: str = "prodigy4"
    ) -> None:
        """Initialize the Leggett & Platt Okin controller."""
        super().__init__(coordinator)
        if app_profile not in LEGGETT_PROFILES:
            raise ValueError(f"Unknown Leggett app profile: {app_profile}")
        self.profile = LEGGETT_PROFILES[cast(LeggettKey, app_profile)]
        self._app_profile = self.profile.key
        # Prodigy CE's box has a Stop of its own and runs a recall by itself. The manuals of
        # the others (Prodigy 2, 2L and U Series) say to hold a position button, unless the
        # base is set to "one touch". There "any other button" stops the base.
        self._holds_positions = "cu170_stop" not in self.profile.keys
        if self._holds_positions:
            words = [self.profile.keys[key] for key in _POSITION_KEYS if key in self.profile.keys]
            self.position_frames = frozenset(
                build(word) for word in words for build in (frame, gateway_frame)
            )
            self.motor_frames = frozenset(
                build(word) for word in range(1, 0x100) for build in (frame, gateway_frame)
            )
        self._device_information: dict[str, str] = {}
        self._device_information_read: set[str] = set()
        self._motor_state: dict[str, MotorDirection] = {}
        self._stream_client: BleakClient | None = None
        self._protocol_revision = self._detect_protocol_revision()
        self._notification_led_mask: int | None = None
        self._notification_status: int | None = None
        self._cu170_status_mask: int | None = None
        self._light_is_on: bool | None = None
        self._light_state_changed = asyncio.Event()
        self._notify_started: set[str] = set()
        self._notifications_stopped = False
        self._settings_initialized = False
        _LOGGER.debug(
            "LeggettOkinController initialized (protocol revision: %s)",
            self._protocol_revision if self._protocol_revision is not None else "unknown",
        )

    @property
    def control_characteristic_uuid(self) -> str:
        """Return the UUID of the control characteristic."""
        return WRITE_UUID

    # Capability properties
    @property
    def supports_preset_anti_snore(self) -> bool:
        """Expose one-shot Snore only for profiles with an autonomous recall."""
        return self._app_profile != "useries"

    @property
    def supports_lights(self) -> bool:
        """Return True - Okin beds support under-bed lighting."""
        return True

    @property
    def supports_light_state_feedback(self) -> bool:
        """Only the Prodigy CE hardware has a verified light-state mapping."""
        # LP Control drives the same LP BED (CU170) receiver.
        return self._app_profile in ("prodigy4", "lp_control")

    @property
    def supports_discrete_light_control(self) -> bool:
        """Return False - Okin only supports toggle, not discrete on/off."""
        return False

    @property
    def supports_memory_presets(self) -> bool:
        """U-Series memories require an explicit held-control duration."""
        return self._app_profile != "useries"

    @property
    def memory_slot_count(self) -> int:
        """Return only the memories directly reachable in the selected app."""
        return self.profile.memory_slots

    @property
    def supports_memory_programming(self) -> bool:
        """Only the Prodigy apps prove the automated two-stage store sequence."""
        return self._app_profile != "useries"

    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return self._app_profile == "lp_control"

    @property
    def memory_slots_programmed_by_presets(self) -> frozenset[int]:
        return frozenset(range(1, self.memory_slot_count + 1)) if self._app_profile == "lp_control" else frozenset()

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return tuple(confirmed_memory_button(slot) for slot in sorted(self.memory_slots_programmed_by_presets))

    @property
    def memory_slot_names(self) -> tuple[str | None, ...]:
        """Return the three editable favorites and fixed Snore entry."""
        if self._app_profile == "useries":
            return ("Memory 1", "Memory 2")
        if self._app_profile == "lp_control":
            return ("Memory 1", "Memory 2", "Memory 3", "Memory 4")
        return ("Favorite 1", "Favorite 2", "Snore", "Favorite 3")

    def is_memory_slot_programmable(self, memory_num: int) -> bool:
        """Return False for the APK's fixed Snore entry in slot 3.

        LP Control's save page saves all four memories.
        """
        if self._app_profile == "lp_control":
            return 1 <= memory_num <= self.profile.memory_slots
        return self.supports_memory_programming and memory_num in (1, 2, 4)

    @property
    def supports_preset_zero_g(self) -> bool:
        """LP Control's Zero Gravity tile recalls memory 1."""
        return "zero_g" in self.profile.keys

    async def preset_zero_g(self) -> None:
        if (key := self.profile.keys.get("zero_g")) is None:
            await super().preset_zero_g()
            return
        await self._recall(key)

    @property
    def app_profile(self) -> str:
        """Return the explicitly selected app generation."""
        return self._app_profile

    @property
    def supports_massage(self) -> bool:
        return True

    @property
    def supports_control_mode_configuration(self) -> bool:
        return self.profile.control_mode is not None

    @property
    def supports_control_mode_press_and_hold(self) -> bool:
        """CU170 hardware treats the app's SET+FLAT chord as a factory reset."""
        return self.supports_control_mode_configuration and self._app_profile != "prodigy4"

    @property
    def supports_sleep_timer(self) -> bool:
        return True

    @property
    def supports_alarm_timer(self) -> bool:
        return True

    @property
    def sleep_timer_memory_options(self) -> tuple[int, ...]:
        # U-Series has a timer-only third memory and a separate Flat action;
        # LP Control offers Flat, memory 1 and memory 2.
        if self._app_profile == "lp_control":
            return (0, 1, 2)
        return (0, 1, 2, 3) if self._app_profile == "useries" else (1, 2, 3, 4)

    @property
    def sleep_timer_duration_options(self) -> tuple[int, ...]:
        return USERIES_SLEEP_MINUTES if self._app_profile == "useries" else ()

    @property
    def supports_held_control(self) -> bool:
        return True

    # Held control -> profile key.
    _HELD_CONTROLS = {
        "flat": "flat",
        "snore": "anti_snore",
        "lights_toggle": "light",
        "massage_toggle": "massage_step",
        "massage_wave": "massage_wave_step",
        "massage_head_up": "massage_head_up",
        "massage_head_down": "massage_head_down",
        "massage_foot_up": "massage_foot_up",
        "massage_foot_down": "massage_foot_down",
    }
    @property
    def held_control_options(self) -> tuple[str, ...]:
        # A base set to "press and hold" reaches a memory only while its key is held.
        memories = tuple(f"memory_{slot}" for slot in range(1, self.profile.memory_slots + 1))
        store = ("store",) if self._app_profile == "useries" else ()
        return (*self._HELD_CONTROLS, *memories, *store)

    async def hold_control(self, control: str, duration_ms: int) -> None:
        """Reproduce a bounded app button hold with its ordinary zero release."""
        if control not in self.held_control_options:
            raise ValueError(f"Unsupported held control for {self._app_profile}: {control}")
        if (
            isinstance(duration_ms, bool)
            or not isinstance(duration_ms, int)
            or not 100 <= duration_ms <= 60000
        ):
            raise ValueError("Held duration must be an integer from 100 to 60000 ms")
        key = "memory_store" if control == "store" else self._HELD_CONTROLS.get(control, control)
        command = self.profile.keys[key]
        client = self.client
        if client is None:
            raise BedNotConnectedError
        completed = False
        deadline = asyncio.get_running_loop().time() + duration_ms / 1000
        try:
            await self.write_command(
                self._build_command(command),
                repeat_count=(duration_ms + 99) // 100,
                repeat_delay_ms=100,
                deadline=deadline,
                expected_client=client,
            )
            await self._wait_hold_deadline(deadline)
            completed = True
        finally:
            await self._send_release_frames(control, raise_on_error=completed, expected_client=client)

    async def set_sleep_timer(self, minutes: int, memory_num: int = 1) -> None:
        """Schedule the profile's proven sleep action; successful timers have no zero tail."""
        word, plain = leggett_sleep_timer(self.profile, minutes, memory_num)
        await self._send_special(frame(word) if plain else self._build_command(word))

    async def cancel_sleep_timer(self) -> None:
        await self._recall(self.profile.keys["sleep_cancel"])

    @property
    def alarm_capability(self) -> AlarmCapability | None:
        # The bed counts down to the alarm; Home Assistant turns the time into minutes.
        return AlarmCapability() if self.supports_alarm_timer else None

    def validate_alarm(self, alarm: AlarmRequest) -> None:
        if alarm.enabled and alarm.minutes_until() > 1440:
            raise AlarmError(
                "alarm_too_far", "The bed's alarm can be at most 24 hours ahead; choose a nearer time"
            )

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        if alarm.enabled:
            await self.set_alarm_timer(min(1440, alarm.minutes_until(dt_util.now())))
        else:
            await self.cancel_alarm_timer()

    async def set_alarm_timer(self, minutes: int) -> None:
        await self._recall(leggett_alarm(self.profile, minutes))

    async def cancel_alarm_timer(self) -> None:
        await self._recall(leggett_alarm(self.profile, None))

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        """Publish opaque feedback without assigning unsupported hardware semantics."""
        return (
            ControllerStateSensorSpec(
                key="leggett_led_mask",
                translation_key="leggett_led_mask",
                state_key=LED_MASK,
                icon="mdi:led-outline",
                entity_registry_enabled_default=False,
            ),
            ControllerStateSensorSpec(
                key="leggett_status",
                translation_key="leggett_status",
                state_key=STATUS,
                icon="mdi:information-outline",
                entity_registry_enabled_default=False,
            ),
        )

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        """Expose the app's alarm/timer indicators, not reconstructed timer settings."""
        return (
            ControllerStateBinarySensorSpec(
                key="leggett_alarm_indicator",
                translation_key="leggett_alarm_indicator",
                state_key=ALARM_INDICATOR,
                icon="mdi:alarm",
                entity_registry_enabled_default=True,
                entity_category=None,
            ),
            ControllerStateBinarySensorSpec(
                key="leggett_sleep_timer_indicator",
                translation_key="leggett_sleep_timer_indicator",
                state_key=SLEEP_TIMER_INDICATOR,
                icon="mdi:timer-outline",
                entity_registry_enabled_default=True,
            ),
        )

    @property
    def _display_led_mask(self) -> int | None:
        mask = self._notification_led_mask
        # U-Series deliberately hides every indicator when any low byte bit is set.
        if self._app_profile == "useries" and mask is not None and mask & 0xFF:
            return 0
        return mask

    @property
    def requires_notification_channel(self) -> bool:
        """Subscribe to the app's status channels even without position sensing."""
        return True

    @property
    def protocol_diagnostics(self) -> dict[str, Any]:
        """Report resolved framing and the APK-parsed opaque status mask."""
        led_mask = self._notification_led_mask
        display_mask = self._display_led_mask
        return {
            "app_profile": self._app_profile,
            "device_information": dict(self._device_information),
            "protocol_revision": self._protocol_revision,
            "revision_selector_present": (
                self._protocol_revision == 1 if self._protocol_revision is not None else None
            ),
            "notification_led_mask": f"0x{led_mask:08x}" if led_mask is not None else None,
            "notification_status": self._notification_status,
            "alarm_armed": (
                bool(self._cu170_status_mask & CU170_ALARM_MASK)
                if self._cu170_status_mask is not None
                else bool(display_mask & 0x4000) if display_mask is not None else None
            ),
            "sleep_timer_armed": (
                bool(self._cu170_status_mask & CU170_SLEEP_MASK)
                if self._cu170_status_mask is not None
                else bool(display_mask & 0x8000) if display_mask is not None else None
            ),
            "under_bed_lights_on": self._light_is_on,
            "notification_characteristics": sorted(self._notify_started),
            "settings_initialized": self._settings_initialized,
        }

    @property
    def has_pillow_support(self) -> bool:
        """Return True - the third actuator moves the pillow platform."""
        return "pillow" in self.profile.axes

    @property
    def has_lumbar_support(self) -> bool:
        """Return True - Okin beds have lumbar motor control."""
        return "lumbar" in self.profile.axes

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        """Expose only the actuators present in the selected app surface."""
        specs = (
            MotorControlSpec(
                key="head",
                translation_key="head",
                open_fn=lambda ctrl: ctrl.move_head_up(),
                close_fn=lambda ctrl: ctrl.move_head_down(),
                stop_fn=lambda ctrl: ctrl.move_head_stop(),
            ),
            MotorControlSpec(
                key="lumbar",
                translation_key="lumbar",
                open_fn=lambda ctrl: ctrl.move_lumbar_up(),
                close_fn=lambda ctrl: ctrl.move_lumbar_down(),
                stop_fn=lambda ctrl: ctrl.move_lumbar_stop(),
            ),
            MotorControlSpec(
                key="pillow",
                translation_key="pillow",
                open_fn=lambda ctrl: ctrl.move_pillow_up(),
                close_fn=lambda ctrl: ctrl.move_pillow_down(),
                stop_fn=lambda ctrl: ctrl.move_pillow_stop(),
            ),
            MotorControlSpec(
                key="feet",
                translation_key="feet",
                open_fn=lambda ctrl: ctrl.move_feet_up(),
                close_fn=lambda ctrl: ctrl.move_feet_down(),
                stop_fn=lambda ctrl: ctrl.move_feet_stop(),
            ),
        )
        return tuple(
            spec
            for spec in specs
            if (spec.key != "pillow" or self.has_pillow_support)
            and (spec.key != "lumbar" or self.has_lumbar_support)
        )

    def _available_characteristic_uuids(self) -> frozenset[str] | None:
        """Return discovered characteristic UUIDs, or None before discovery."""
        client = self.client
        services = getattr(client, "services", None) if client is not None else None
        if services is None:
            return None

        try:
            return frozenset(
                str(characteristic.uuid).lower()
                for service in services
                for characteristic in getattr(service, "characteristics", ())
            )
        except TypeError:
            return None

    def _detect_protocol_revision(self) -> int | None:
        """Select R1 only when the APK's selector characteristic is present."""
        client = self.client
        services = getattr(client, "services", None) if client is not None else None
        if services is None:
            return None

        try:
            service = next(
                (
                    service
                    for service in services
                    if str(getattr(service, "uuid", "")).lower()
                    == SERVICE_UUID
                ),
                None,
            )
        except TypeError:
            return None
        if service is None:
            return None

        characteristic_uuids = {
            str(characteristic.uuid).lower()
            for characteristic in getattr(service, "characteristics", ())
        }
        if WRITE_UUID not in characteristic_uuids:
            return None
        return int(REVISION_SELECTOR_UUID in characteristic_uuids)

    def _build_command(self, command_value: int) -> bytes:
        """Build the runtime-selected revision-0 or revision-1 command."""
        if self._protocol_revision is None:
            self._protocol_revision = self._detect_protocol_revision()
        if self._protocol_revision is None:
            raise ConnectionError("Leggett key characteristic is not resolved")
        if self._protocol_revision == 0:
            return gateway_frame(command_value)
        return frame(command_value)

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
        *,
        deadline: float | None = None,
        expected_client: BleakClient | None = None,
    ) -> None:
        """Write an unconfirmed stream; duration-bound holds stop starting late writes."""
        if deadline is not None:
            loop = asyncio.get_running_loop()
            cancel = cancel_event or self._coordinator.cancel_command
            for _ in range(repeat_count):
                started = loop.time()
                if started >= deadline or cancel.is_set():
                    break
                await self._write_gatt_with_retry(
                    self.control_characteristic_uuid,
                    command,
                    cancel_event=cancel,
                    response=False,
                    expected_client=expected_client,
                )
                await self._wait_hold_deadline(min(started + repeat_delay_ms / 1000, deadline))
            return
        await self._write_gatt_with_retry(
            self.control_characteristic_uuid,
            command,
            repeat_count=repeat_count,
            repeat_delay_ms=repeat_delay_ms,
            cancel_event=cancel_event,
            response=False,
            wall_clock_pacing=True,
            expected_client=expected_client,
        )

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        """Subscribe to the status channels recovered from Prodigy CE."""
        self._notify_callback = callback
        client = self.client
        if client is None or not client.is_connected:
            _LOGGER.warning("Cannot start Leggett Okin notifications: not connected")
            return

        self._protocol_revision = self._detect_protocol_revision()
        self._notifications_stopped = False
        characteristic_uuids = self._available_characteristic_uuids() or frozenset()
        candidates = (STATUS_UUID,)
        if self.supports_control_mode_configuration:
            candidates += (SETTINGS_NOTIFY_UUID,)
        settings_started_now = False
        for characteristic_uuid in candidates:
            normalized_uuid = characteristic_uuid.lower()
            if (
                normalized_uuid not in characteristic_uuids
                or normalized_uuid in self._notify_started
            ):
                continue
            try:
                async with self._ble_lock:
                    await client.start_notify(characteristic_uuid, self._handle_notification)
                self._notify_started.add(normalized_uuid)
                settings_started_now |= (
                    normalized_uuid == SETTINGS_NOTIFY_UUID
                )
            except BleakError as err:
                _LOGGER.debug(
                    "Could not start Leggett Okin notifications on %s: %s",
                    characteristic_uuid,
                    err,
                )

        if (
            (
                settings_started_now
                or SETTINGS_NOTIFY_UUID in self._notify_started
            )
            and not self._settings_initialized
            and not self._coordinator.cancel_command.is_set()
            and SETTINGS_WRITE_UUID in characteristic_uuids
        ):
            try:
                await self._write_gatt_with_retry(
                    SETTINGS_WRITE_UUID,
                    SETTINGS_INIT,
                    response=True,
                    log_errors=False,
                )
                self._settings_initialized = not self._coordinator.cancel_command.is_set()
            except (BleakError, ConnectionError) as err:
                _LOGGER.debug("Could not initialize Leggett Okin settings: %s", err)

        if (
            self.supports_light_state_feedback
            and self._light_is_on is None
            and STATUS_UUID in self._notify_started
            and not self._coordinator.cancel_command.is_set()
        ):
            await self._request_status()

        await self._read_device_information(characteristic_uuids)

    async def _request_status(self) -> None:
        # The app starts with idle frames. CU170 replies with live status,
        # so subscribe first and use zero, which does not toggle the light.
        await self.write_command(
            self._build_command(0),
            repeat_count=self.profile.hold.releases,
            repeat_delay_ms=self.profile.hold.release_ms,
        )

    async def _read_device_information(self, available: frozenset[str]) -> None:
        """Read the six standard fields serially; values never select capabilities."""
        fields = {
            "2a29": "manufacturer",
            "2a24": "model",
            "2a25": "serial",
            "2a27": "hardware",
            "2a26": "firmware",
            "2a28": "software",
        }
        client = self.client
        if client is None:
            return
        for short_uuid, name in fields.items():
            if self._coordinator.cancel_command.is_set():
                break
            uuid = f"0000{short_uuid}-0000-1000-8000-00805f9b34fb"
            if uuid not in available or uuid in self._device_information_read:
                continue
            try:
                async with self._ble_lock:
                    value = await asyncio.wait_for(
                        client.read_gatt_char(uuid), DEVICE_INFO_READ_TIMEOUT
                    )
                self._device_information[name] = (
                    bytes(value).decode("utf-8", errors="replace").rstrip("\0")
                )
                self._device_information_read.add(uuid)
            except (BleakError, ConnectionError, TimeoutError) as err:
                _LOGGER.debug("Could not read Leggett %s information: %s", name, err)

    def _handle_notification(self, sender: object, data: bytearray) -> None:
        """Forward raw data and retain the APK's opaque LED/status result."""
        characteristic_uuid = str(getattr(sender, "uuid", sender)).lower()
        payload = bytes(data)
        self.forward_raw_notification(characteristic_uuid, payload)
        if self._notifications_stopped:
            return
        if (
            self.supports_light_state_feedback
            and characteristic_uuid == STATUS_UUID
            and payload[:2] == b"\x09\x0b"
        ):
            # Receipts contain the pre-command state; subsequent spontaneous
            # notifications contain the new state. Process both, without
            # consuming one notification as an acknowledgement of one write.
            mask = parse_receipt(payload)
            if mask is None:
                return
            self._cu170_status_mask = mask
            self._light_is_on = bool(mask & CU170_LIGHT_MASK)
            self._notification_led_mask = mask
            self._notification_status = None
            self._light_state_changed.set()
            self.forward_controller_state_updates(
                LED_MASK(mask),
                STATUS(None),
                ALARM_INDICATOR(bool(mask & CU170_ALARM_MASK)),
                SLEEP_TIMER_INDICATOR(bool(mask & CU170_SLEEP_MASK)),
                UNDER_BED_LIGHTS_ON(bool(mask & CU170_LIGHT_MASK)),
            )
            return
        # The optional settings channel must not replace live CU170 status.
        if self._cu170_status_mask is not None:
            return
        parsed = parse_status(payload)
        if parsed is None:
            return
        self._notification_led_mask, self._notification_status = parsed
        display_mask = self._display_led_mask or 0
        self.forward_controller_state_updates(
            LED_MASK(parsed[0]),
            STATUS(parsed[1]),
            ALARM_INDICATOR(bool(display_mask & 0x4000)),
            SLEEP_TIMER_INDICATOR(bool(display_mask & 0x8000)),
        )

    def on_disconnect(self) -> None:
        """Forget the light report of the dropped link."""
        if self.supports_light_state_feedback and self._light_is_on is not None:
            self._light_is_on = None
            self.forward_controller_state_update(UNDER_BED_LIGHTS_ON, None)

    async def stop_notify(self) -> None:
        """Stop subscriptions and discard feedback, including on failed shutdown."""
        self._notify_callback = None
        self._notifications_stopped = True
        self._device_information_read.clear()
        self._protocol_revision = None
        client = self.client
        try:
            if client is not None and client.is_connected:
                for characteristic_uuid in tuple(self._notify_started):
                    try:
                        async with self._ble_lock:
                            await client.stop_notify(characteristic_uuid)
                    except BleakError as err:
                        _LOGGER.debug(
                            "Could not stop Leggett Okin notifications on %s: %s",
                            characteristic_uuid,
                            err,
                        )
        finally:
            self._notify_started.clear()
            self._settings_initialized = False
            self._cu170_status_mask = None
            self._light_is_on = None
            self._notification_led_mask = None
            self._notification_status = None
            if self.supports_light_state_feedback:
                self.forward_controller_state_update(UNDER_BED_LIGHTS_ON, None)

    def motor_pulse_settings(self) -> tuple[int, int]:
        """Keep movement streams at the proven CU170 cadence."""
        pulse_count, _ = super().motor_pulse_settings()
        return pulse_count, LEGGETT_REFRESH_MS

    def _get_move_command(self) -> int:
        """Sum the keys of every held motor into one command word."""
        return sum(
            self.profile.keys[f"{motor}_{direction.value}"]
            for motor, direction in self._motor_state.items()
        )

    async def _move_motor(self, motor: str, direction: MotorDirection) -> None:
        """Move a motor in a direction or stop it."""
        if motor == "pillow" and not self.has_pillow_support:
            raise NotImplementedError("This Leggett app profile has no pillow control")
        if motor == "lumbar" and not self.has_lumbar_support:
            raise NotImplementedError("This Leggett app profile has no lumbar control")
        if direction == MotorDirection.STOP:
            if self._holds_positions and self._position_may_run:
                await self.stop_all()
                return
            self._motor_state.pop(motor, None)
        else:
            self._motor_state[motor] = direction
        command = self._get_move_command()
        client = self.client

        completed = False
        try:
            if command:
                pulse_count, pulse_delay_ms = self.motor_pulse_settings()
                await self.write_command(
                    self._build_command(command),
                    repeat_count=pulse_count,
                    repeat_delay_ms=pulse_delay_ms,
                    expected_client=client,
                )
            completed = True
        finally:
            self._motor_state = {}
            # The release burst is this protocol's stop. If the movement itself
            # succeeded, losing the release can leave the bed running, so it has
            # to surface. If we are already unwinding it is cleanup and must not
            # mask the original error.
            await self._send_release_frames("motor movement", raise_on_error=completed, expected_client=client)

    async def _send_release_frames(
        self,
        context: str,
        *,
        raise_on_error: bool = False,
        repeat_count: int | None = None,
        expected_client: BleakClient | None = None,
    ) -> None:
        """Send the release burst that ends a held keycode.

        Ordinary button release emits the profile's zero frames (four). Callers
        with a protocol-specific lifecycle can select another proven count. The
        release gets a fresh cancel event so a stop request cannot suppress it.

        ``raise_on_error`` is for callers where the burst *is* the operation, so
        a failure must reach the user. Cleanup callers leave it False: they are
        already unwinding and have their own error to report.
        """

        client = expected_client if expected_client is not None else self.client

        async def send_release() -> None:
            if client is not None and self.client is not client:
                raise ConnectionError("Motor release belongs to a previous BLE connection")
            await self.write_command(
                self._build_command(0),
                repeat_count=self.profile.hold.releases if repeat_count is None else repeat_count,
                repeat_delay_ms=self.profile.hold.release_ms,
                cancel_event=asyncio.Event(),
                expected_client=client,
            )

        release = asyncio.ensure_future(send_release())
        try:
            await asyncio.shield(release)
        except asyncio.CancelledError:
            # Returning here would hand the command lock back mid-burst: the
            # coordinator would start the replacement command while the shielded
            # task was still emitting zero frames, and those frames would stop
            # the movement it had just started. The burst is bounded (~300ms),
            # so wait it out before propagating.
            while not release.done():
                with contextlib.suppress(asyncio.CancelledError, BleakError, ConnectionError):
                    await asyncio.shield(release)
            if not release.cancelled() and isinstance(err := release.exception(), Exception):
                note_release_failed(err)
            raise
        except (BleakError, ConnectionError) as err:
            note_release_failed(err)
            # Losing release can leave a held command active.
            _LOGGER.warning(
                "Failed to send release frames after %s; the bed may still be moving",
                context,
                exc_info=True,
            )
            if raise_on_error:
                raise

    # Motor control methods
    async def move_head_up(self) -> None:
        """Move head up."""
        await self._move_motor("head", MotorDirection.UP)

    async def move_head_down(self) -> None:
        """Move head down."""
        await self._move_motor("head", MotorDirection.DOWN)

    async def move_head_stop(self) -> None:
        """Stop head motor."""
        await self._move_motor("head", MotorDirection.STOP)

    async def move_back_up(self) -> None:
        """Move back up (same as head)."""
        await self.move_head_up()

    async def move_back_down(self) -> None:
        """Move back down (same as head)."""
        await self.move_head_down()

    async def move_back_stop(self) -> None:
        """Stop back motor."""
        await self.move_head_stop()

    async def move_legs_up(self) -> None:
        """Move legs up."""
        await self._move_motor("feet", MotorDirection.UP)

    async def move_legs_down(self) -> None:
        """Move legs down."""
        await self._move_motor("feet", MotorDirection.DOWN)

    async def move_legs_stop(self) -> None:
        """Stop legs motor."""
        await self._move_motor("feet", MotorDirection.STOP)

    async def move_feet_up(self) -> None:
        """Move feet up."""
        await self.move_legs_up()

    async def move_feet_down(self) -> None:
        """Move feet down."""
        await self.move_legs_down()

    async def move_feet_stop(self) -> None:
        """Stop feet motor."""
        await self.move_legs_stop()

    async def stop_all(self) -> None:
        """Release held keys and end a position that runs by itself.

        An explicit stop must not report success when it never reached the bed,
        so failures propagate here rather than being logged and swallowed.
        """
        self._motor_state = {}
        client = self.client
        if client is None:
            raise BedNotConnectedError
        if self._holds_positions:
            head_up = self._build_command(self.profile.keys["head_up"])
            await self._press_then_stop(
                lambda: self.write_command(head_up, cancel_event=asyncio.Event(), expected_client=client),
                lambda: self._send_release_frames("stop_all", raise_on_error=True, expected_client=client),
                repeat=True,
            )
            return
        completed = False
        try:
            if "cu170_stop" in self.profile.keys:
                await self.write_command(
                    self._build_command(self.profile.keys["cu170_stop"]),
                    cancel_event=asyncio.Event(),
                    expected_client=client,
                )
            completed = True
        finally:
            await self._send_release_frames("stop_all", raise_on_error=completed, expected_client=client)

    # Merged stream (#516): Prodigy CE and U Series OR every held key into one
    # word; releasing a key sends the next word without its bit.
    @property
    def stream_tick_s(self) -> float:
        return LEGGETT_REFRESH_MS / 1000

    @contextlib.asynccontextmanager
    async def stream_session(self) -> AsyncGenerator[None]:
        client = self.client
        if client is None:
            raise BedNotConnectedError
        self._stream_client = client
        try:
            yield
        finally:
            self._stream_client = None

    def _stream_word(self, members: tuple[StreamMember, ...]) -> int:
        word = 0
        for member in members:
            key = f"{member.motor}_{member.action}"
            if key not in self.profile.keys:
                raise ValueError(f"{self._app_profile} has no {key} key")
            word |= self.profile.keys[key]
        return word

    async def write_stream_tick(self, members: tuple[StreamMember, ...]) -> None:
        await self.write_command(self._build_command(self._stream_word(members)), expected_client=self._stream_client)

    async def end_stream_member(
        self, member: StreamMember, remaining: tuple[StreamMember, ...]
    ) -> None:
        # The last member out leaves its release to ``release_stream``. The
        # reduced word carries only members a tick has started, so the stream
        # times every member from the tick that introduces it; a newcomer
        # follows on the next tick, which a membership change brings at once.
        if remaining:
            started = tuple(m for m in remaining if m.wire_started is not None)
            await self.write_command(
                self._build_command(self._stream_word(started)),
                cancel_event=asyncio.Event(),
                expected_client=self._stream_client,
            )

    async def release_stream(self) -> None:
        await self._send_release_frames("merged stream", raise_on_error=True, expected_client=self._stream_client)

    async def _go_to(self, command: int) -> None:
        """Press a memory or Snore key the way this box needs it."""
        if self._holds_positions:
            await self._hold_position(command)
        else:
            await self._recall(command)

    async def _recall(self, command: int) -> None:
        """Send a one-shot recall burst.

        Recall is a fixed burst and then silence: the control box drives
        the move to completion on its own. This is the one command family the
        app deliberately leaves unterminated, so no release frames follow -
        they could cancel the motion the recall just started.
        """
        await self._send_special(self._build_command(command))

    async def _send_special(self, packet: bytes) -> None:
        """Leave successful special bursts unterminated; cancel partial bursts safely."""
        recall = self.profile.recall
        assert recall is not None
        client = self.client
        if client is None:
            raise BedNotConnectedError
        completed = False
        try:
            await self.write_command(
                packet,
                repeat_count=recall.repeats,
                repeat_delay_ms=recall.repeat_ms,
                expected_client=client,
            )
            completed = not self._coordinator.cancel_command.is_set()
        finally:
            if not completed:
                await self._send_release_frames("interrupted special command", expected_client=client)

    async def preset_flat(self) -> None:
        """Tap Flat on the LP Control route, or sustain an explicit hold."""
        if self._app_profile == "lp_control" and self.leased_hold_refreshes(LEGGETT_REFRESH_MS) is None:
            await self._recall(self.profile.keys["flat"])
            return
        await self._hold_position(self.profile.keys["flat"])

    async def _hold_position(self, command: int) -> None:
        """Stream a position key for roughly the time a full recline takes, then release it.

        The bed moves only while frames keep arriving.
        """
        # The setup flows accept any integer for the pulse delay, and this hold
        # is a fixed duration, so a small or nonpositive value would expand it
        # into tens of thousands of sequential writes and flood the proxy (a
        # stored 0 would divide by zero outright). Streaming faster than the
        # protocol's proven cadence buys nothing here, so floor it at that.
        _, pulse_delay_ms = self.motor_pulse_settings()
        pulse_delay_ms = max(pulse_delay_ms, LEGGETT_REFRESH_MS)
        repeat_count = max(1, round(LEGGETT_POSITION_HOLD_MS / pulse_delay_ms))
        client = self.client
        if client is None:
            raise BedNotConnectedError
        completed = False
        try:
            await self.write_command(
                self._build_command(command),
                repeat_count=repeat_count,
                repeat_delay_ms=pulse_delay_ms,
                expected_client=client,
            )
            completed = True
        finally:
            await self._send_release_frames("a position", raise_on_error=completed, expected_client=client)

    async def preset_memory(self, memory_num: int) -> None:
        """Go to memory preset."""
        command = self.profile.keys.get(f"memory_{memory_num}")
        if command is None or not 1 <= memory_num <= self.memory_slot_count:
            _LOGGER.warning("Invalid memory slot for recall: %d", memory_num)
            return
        if self._app_profile == "useries":
            raise NotImplementedError("Use hold_control with an explicit memory duration")
        await self._go_to(command)

    async def program_memory(self, memory_num: int) -> None:
        """Store the current position into a memory slot.

        There is no program opcode. The box is armed by holding MEMORY_STORE
        for ~5s, then records whichever slot keycode is held for the following
        ~2s. The final reset produces the normal release burst; the intermediate
        reset and slot assignment are consecutive app calls.
        """
        if not self.is_memory_slot_programmable(memory_num):
            _LOGGER.warning("Memory slot %d is fixed and cannot be programmed", memory_num)
            return

        command = self.profile.keys.get(f"memory_{memory_num}")
        if command is None:
            _LOGGER.warning("Invalid memory slot for programming: %d", memory_num)
            return
        if self._app_profile == "lp_control":
            await self._program_lp_control_memory(command)
            return
        store_ms, slot_ms = LEGGETT_STORE_HOLD_MS

        _LOGGER.debug("Arming memory store for slot %d", memory_num)
        completed = False
        try:
            await self._hold_keycode(self.profile.keys["memory_store"], store_ms)
            if self._coordinator.cancel_command.is_set():
                return
            # The app resets and selects the slot in the same callback. Any
            # intervening zero is a scheduling race, not a required pause.
            with self._no_recall():  # The armed box saves with this key.
                await self._hold_keycode(command, slot_ms)
            completed = True
        finally:
            # On the success path this release ends the sequence, so a failure
            # means the slot keycode may still be asserted and must surface. If
            # we are already unwinding it is cleanup, and must not mask the
            # exception that got us here.
            await self._send_release_frames("memory store slot", raise_on_error=completed)

    async def _program_lp_control_memory(self, slot: int) -> None:
        cancel = self._coordinator.cancel_command
        client = self.client
        if client is None:
            raise self.not_supported("saving a memory without a BLE link")
        store_frame = self._build_command(self.profile.keys["memory_store"])
        slot_frame = self._build_command(slot)
        await self._write_gatt_with_retry(
            WRITE_UUID, store_frame, response=False,
            repeat_count=LP_CONTROL_STORE_REPEATS, repeat_delay_ms=LP_CONTROL_STORE_INTERVAL_MS,
            cancel_event=cancel, expected_client=client, wall_clock_pacing=True,
        )
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout((LP_CONTROL_STORE_INTERVAL_MS / 1000) + LP_CONTROL_STORE_SETTLE_S):
                await cancel.wait()
        if cancel.is_set():
            return
        with self._no_recall():
            await self._write_gatt_with_retry(
                WRITE_UUID, slot_frame, response=False, expected_client=client,
            )

    async def _hold_keycode(self, command: int, hold_ms: int) -> None:
        """Stream a keycode for a fixed duration, as a held button would."""
        deadline = asyncio.get_running_loop().time() + hold_ms / 1000
        repeat_count = max(1, round(hold_ms / LEGGETT_REFRESH_MS))
        await self.write_command(
            self._build_command(command),
            repeat_count=repeat_count,
            repeat_delay_ms=LEGGETT_REFRESH_MS,
            deadline=deadline,
        )
        await self._wait_hold_deadline(deadline)

    async def _wait_hold_deadline(self, deadline: float) -> None:
        """Release at the requested time, including the interval after the last frame."""
        remaining = deadline - asyncio.get_running_loop().time()
        if remaining <= 0:
            return
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(remaining):
                await self._coordinator.cancel_command.wait()

    async def preset_anti_snore(self) -> None:
        """Go to anti-snore position (memory slot 3 on this protocol)."""
        if self._app_profile == "useries":
            raise NotImplementedError("Use hold_control with an explicit snore duration")
        await self._go_to(self.profile.keys["anti_snore"])

    async def _set_control_mode(self, key: str, context: str) -> None:
        """Send one of the APK's persistent handset-control mode commands."""
        if not self.supports_control_mode_configuration:
            raise NotImplementedError("Control-mode settings are absent from this app profile")
        if (
            key == "control_mode_press_and_hold"
            and not self.supports_control_mode_press_and_hold
        ):
            raise failed("prodigy_hold_mode_blocked")
        mode = self.profile.control_mode
        assert mode is not None
        command = self.profile.keys[key]
        completed = False
        deadline = asyncio.get_running_loop().time() + mode.repeats * mode.repeat_ms / 1000
        try:
            await self.write_command(
                self._build_command(command),
                repeat_count=mode.repeats,
                repeat_delay_ms=mode.repeat_ms,
            )
            await self._wait_hold_deadline(deadline)
            completed = True
        finally:
            await self._send_release_frames(
                context,
                raise_on_error=completed,
                repeat_count=mode.releases,
            )

    async def set_control_mode_press_and_hold(self) -> None:
        """Require a control to remain held while its action runs."""
        await self._set_control_mode(
            "control_mode_press_and_hold",
            "press-and-hold control mode",
        )

    async def set_control_mode_press_and_release(self) -> None:
        """Allow an action to continue after its control is released."""
        await self._set_control_mode(
            "control_mode_press_and_release",
            "press-and-release control mode",
        )

    async def _tap_keycode(self, command: int, context: str) -> None:
        """Send a keycode as a short press, then release it.

        Lights and massage are ordinary held keycodes in the app, not one-shot
        recalls: a tap leaves one 100 ms interval after writing before release.
        Sending the frame alone can leave the key asserted, so the next press of the same
        control may not register.
        """
        client = self.client
        if client is None:
            raise BedNotConnectedError
        completed = False
        try:
            await self.write_command(self._build_command(command), expected_client=client)
            deadline = (
                asyncio.get_running_loop().time() + self.profile.tap.repeat_ms / 1000
            )
            await self._wait_hold_deadline(deadline)
            completed = True
        finally:
            await self._send_release_frames(context, raise_on_error=completed, expected_client=client)

    # Light methods
    async def lights_toggle(self) -> None:
        """Toggle once, confirming the result when the initial state is known."""
        if self.supports_light_state_feedback and self._light_is_on is not None:
            await self._set_light_state(not self._light_is_on)
        else:
            await self._tap_keycode(self.profile.keys["light"], "lights_toggle")

    async def lights_on(self) -> None:
        """Turn on using verified state, without blindly inverting the light."""
        await self._set_light_state(True)

    async def lights_off(self) -> None:
        """Turn off using verified state, without blindly inverting the light."""
        await self._set_light_state(False)

    async def _set_light_state(self, is_on: bool) -> None:
        if not self.supports_light_state_feedback:
            await self.lights_toggle()
            return
        # Without the status subscription no report can arrive.
        if STATUS_UUID not in self._notify_started:
            known = self._light_is_on is not None
        else:
            known = await self.await_report(
                lambda: self._light_is_on is not None, self._request_status
            )
        if not known:
            if self._coordinator.cancel_command.is_set():
                return
            raise failed("light_state_unknown")
        if self._light_is_on == is_on:
            return
        try:
            await self._tap_keycode(self.profile.keys["light"], "lights_toggle")
            async with asyncio.timeout(LIGHT_STATE_TIMEOUT_S):
                while self._light_is_on != is_on:
                    self._light_state_changed.clear()
                    await self._light_state_changed.wait()
        except TimeoutError as err:
            self._light_is_on = None
            self.forward_controller_state_update(UNDER_BED_LIGHTS_ON, None)
            raise failed("light_not_confirmed") from err
        except (asyncio.CancelledError, BleakError, ConnectionError):
            self._light_is_on = None
            self.forward_controller_state_update(UNDER_BED_LIGHTS_ON, None)
            raise

    # Massage methods
    #
    # There is deliberately no ``massage_off`` override: massage power is a
    # single toggle keycode with no discrete off. ``supports_massage_off_control``
    # detects the capability by checking whether the subclass overrides
    # ``massage_off``, so overriding it just to raise NotImplementedError would
    # advertise a massage-off button that can only ever fail (issue #368).
    async def massage_head_up(self) -> None:
        """Increase head massage intensity."""
        await self._tap_keycode(self.profile.keys["massage_head_up"], "massage_head_up")

    async def massage_head_down(self) -> None:
        """Decrease head massage intensity."""
        await self._tap_keycode(self.profile.keys["massage_head_down"], "massage_head_down")

    async def massage_foot_up(self) -> None:
        """Increase foot massage intensity."""
        await self._tap_keycode(self.profile.keys["massage_foot_up"], "massage_foot_up")

    async def massage_foot_down(self) -> None:
        """Decrease foot massage intensity."""
        await self._tap_keycode(self.profile.keys["massage_foot_down"], "massage_foot_down")

    async def massage_toggle(self) -> None:
        """Toggle massage / step through modes."""
        await self._tap_keycode(self.profile.keys["massage_step"], "massage_toggle")

    @property
    def supports_massage_off_control(self) -> bool:
        return self._app_profile == "lp_control"

    @property
    def supports_head_massage_toggle_control(self) -> bool:
        return self._app_profile == "lp_control"

    @property
    def supports_foot_massage_toggle_control(self) -> bool:
        return self._app_profile == "lp_control"

    async def massage_off(self) -> None:
        if not self.supports_massage_off_control:
            await super().massage_off()
            return
        await self.write_command(self._build_command(self.profile.keys["massage_stop"]))

    async def massage_head_toggle(self) -> None:
        if not self.supports_head_massage_toggle_control:
            await super().massage_head_toggle()
            return
        await self.write_command(self._build_command(self.profile.keys["massage_head_toggle"]))

    async def massage_foot_toggle(self) -> None:
        if not self.supports_foot_massage_toggle_control:
            await super().massage_foot_toggle()
            return
        await self.write_command(self._build_command(self.profile.keys["massage_foot_toggle"]))

    async def massage_mode_step(self) -> None:
        """Step through massage wave patterns."""
        await self._tap_keycode(self.profile.keys["massage_wave_step"], "massage_mode_step")

    # Pillow motor control. Keep the tilt methods as compatibility aliases for
    # service calls or stale entities created by older releases.
    async def move_pillow_up(self) -> None:
        """Move the pillow motor up."""
        await self._move_motor("pillow", MotorDirection.UP)

    async def move_pillow_down(self) -> None:
        """Move the pillow motor down."""
        await self._move_motor("pillow", MotorDirection.DOWN)

    async def move_pillow_stop(self) -> None:
        """Stop the pillow motor."""
        await self._move_motor("pillow", MotorDirection.STOP)

    async def move_tilt_up(self) -> None:
        await self.move_pillow_up()

    async def move_tilt_down(self) -> None:
        await self.move_pillow_down()

    async def move_tilt_stop(self) -> None:
        await self.move_pillow_stop()

    # Lumbar motor control
    async def move_lumbar_up(self) -> None:
        """Move lumbar motor up."""
        await self._move_motor("lumbar", MotorDirection.UP)

    async def move_lumbar_down(self) -> None:
        """Move lumbar motor down."""
        await self._move_motor("lumbar", MotorDirection.DOWN)

    async def move_lumbar_stop(self) -> None:
        """Stop lumbar motor."""
        await self._move_motor("lumbar", MotorDirection.STOP)


async def build_controller(ctx: BuildContext) -> LeggettOkinController:
    """Build the controller for the stored app profile."""
    return LeggettOkinController(
        ctx.coordinator,
        app_profile=ctx.data.get(CONF_LEGGETT_APP_PROFILE, LEGGETT_APP_DEFAULT_PROFILE),
    )
