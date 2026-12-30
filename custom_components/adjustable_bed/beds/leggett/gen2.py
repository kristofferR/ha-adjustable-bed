"""Leggett & Platt Gen2 bed controller implementation.

Also known as the Leggett & Platt "LP Comfort Connect" controller (control box
209-M001, an ESP32-WROOM-32D board). Originally reverse-engineered by MarcusW
and Richard Hopton (smartbed-mqtt); the motor command format and detection here
were corrected from a decompile of the LP Control app
(com.leggett.android.universal) — see docs/beds/leggett-platt.md.

This controller handles Leggett & Platt beds using the Gen2 (Richmat-based) ASCII protocol.

Protocol details:
    Service UUID: 45e25100-3171-4cfc-ae89-1d83cf8d8071
    Write characteristic: 45e25101-3171-4cfc-ae89-1d83cf8d8071
    Read characteristic: 45e25103-3171-4cfc-ae89-1d83cf8d8071
    Command format: ASCII text (e.g., b"MEM 0" for flat preset; motor moves use
        "M {down}:{up}:{stop}").

Connection note:
    The ESP32 controller requires an OS-level BLE bond on every connection. It
    follows the entry's connection mode (stay connected between commands by
    default) and holds the link for the rest of the session once a reconnect
    has stalled, since the box may refuse connections outside its pairing
    window. See coordinator._uses_persistent_connection().

Features (gated per model by the bundled capability profile — see
leggett_gen2_profiles; the bed does not report its feature set over BLE):
    - Motor control (head/back, feet, and pillow/lumbar where present) via "M"
    - Position presets (Flat, Unwind, Sleep, Wake Up, Relax, Anti-Snore)
    - Memory position programming (slot count per model, typically 4)
    - Under-bed lighting: none / on-off toggle / single-colour / RGB per model,
      with live on/off + colour state from 45e25103 notifications
    - Massage control with adjustable strength
    - Live massage levels, wave speed, lock and sensor sensitivity from the same
      notifications
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Generator
from typing import TYPE_CHECKING, Any, Final

from bleak.exc import BleakError
from homeassistant.const import CONF_ADDRESS

from ...card import CARD_MASSAGE
from ...codec.leggett_gen2 import (
    LP_CONTROL_RESPONSE_UUID,
    LP_ESP_VERSION,
    LP_PAIR_ENABLE,
    LP_STM_VERSION,
    control_lock,
    lp_comfort_massage_level,
    lp_control_motion,
    lp_control_sense_status,
    lp_control_stop_uses_fixed_mode,
    lp_sense,
    massage_wave_speed,
    rgb_default,
)
from ...codec.leggett_gen2 import LeggettGen2Commands as LeggettGen2Commands
from ...command_scheduler import (
    Delivery,
    command_frames_counted,
    current_command_context,
    delivered,
)
from ...const import (
    BED_TYPE_LEGGETT_GEN2,
    CONF_BED_TYPE,
    CONF_LEGGETT_GEN2_SPLIT_HEAD,
    CONF_SIDE,
    LEGGETT_GEN2_READ_CHAR_UUID,
    LEGGETT_GEN2_WRITE_CHAR_UUID,
    LEGGETT_VARIANT_MLRM,
)
from ...controller_state import AnyStateKey, StateKey, StateUpdate
from ...errors import BedNotConnectedError, invalid
from ...execution import ExecutionCapabilities
from ...state_keys import (
    LIGHT_LEVEL,
    REMOTE_CONTROL_LOCK,
    UNDER_BED_LIGHTS_ON,
    UNDER_BED_LIGHTS_RGB,
    massage_intensity,
)
from ..base import BedController, require_controller
from ..builder import BuildContext
from ..cancellation import cancellable, settled_within
from ..catalog_buttons import Kind, catalog_button
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerSelectSpec,
    ControllerStateBinarySensorSpec,
    ControllerStateSensorSpec,
    MotorControlSpec,
)
from ..lifecycle import CapabilitySnapshotPolicy
from .gen2_profiles import (
    Gen2Capabilities,
    capabilities_for_product,
    compute_product_id,
    configured_product_id,
    configured_split_head_product,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from bleak import BleakClient

    from ...coordinator import AdjustableBedCoordinator
    from ..lifecycle import ControllerSession

_LOGGER = logging.getLogger(__name__)

_WAVE_SPEED: Final = StateKey[str | None]("leggett_gen2_wave_speed")
_LP_SENSE: Final = StateKey[str | None]("leggett_gen2_lp_sense")
_LP_SENSE_STATUS: Final = StateKey[str | None]("leggett_gen2_lp_sense_status")
_MOVING: Final = StateKey[bool | None]("leggett_gen2_moving")
_MOVING_TO_MEMORY: Final = StateKey[bool | None]("leggett_gen2_moving_to_memory")
_MEMORY_TARGET: Final = StateKey[int | None]("leggett_gen2_memory_target")
_PRESET_HOLD_S: Final = 0.5
_INFO_REPLY_S: Final = 0.5
_STATE_REFRESH_ATTEMPTS: Final = 2
# The massage page's wave speeds (``WSP 0:<speed>``).
_WAVE_SPEEDS: Final = {"slow": 0, "medium": 1, "fast": 2}
# The settings page's LP Sense choices, most sensitive first.
_LP_SENSE_LEVELS: Final = {
    "legacy": ("high", "medium_high", "medium", "medium_low", "low", "off"),
    "levels": ("high", "medium_high", "medium", "medium_low", "low", "off"),
}
# The bed reports the older scale with six codes, two of them for a second time.
_LP_SENSE_REPORTED: Final = {
    "legacy": ("high", "medium", "low", "off", "low", "high"),
    "levels": _LP_SENSE_LEVELS["levels"],
}
# The app spaces the four channels' levels, and sends the mode after them.
_MASSAGE_LEVEL_GAP_S: Final = 0.150
_MASSAGE_MODE_GAP_S: Final = 0.200
# How long a Stop waits for the rest of Massage off.
_MASSAGE_OFF_FINISH_S: Final = 1.0
# How long the first massage mode step waits for the bed's mode.
_MODE_REPORT_WAIT_S: Final = 1.0
_MASSAGE_CHANNELS: Final = {"head": 0, "foot": 1}
_ZONES_BY_CHANNEL: Final = {channel: zone for zone, channel in _MASSAGE_CHANNELS.items()}


class LeggettGen2Controller(BedController):
    """Controller for Leggett & Platt Gen2 beds with ASCII commands over BLE."""

    def __init__(
        self,
        coordinator: AdjustableBedCoordinator,
        manufacturer_data: Mapping[int, bytes] | None = None,
        *,
        entry_data: Mapping[str, object] | None = None,
    ) -> None:
        """Initialize the Leggett & Platt Gen2 controller.

        The bed's feature set is not reported over BLE; it is looked up from the
        bundled per-model profile keyed by a productId derived from the
        advertisement manufacturer data (see leggett_gen2_profiles).
        """
        super().__init__(coordinator)
        self._advertised_product = compute_product_id(manufacturer_data)
        self._uses_saved_layout = entry_data is not None and entry_data.get(CONF_BED_TYPE) == BED_TYPE_LEGGETT_GEN2
        self._configured_product = configured_product_id(entry_data or {})
        self._configured_split_head_product: int | None = None
        self._product = (
            self._advertised_product if self._advertised_product is not None else self._configured_product
        )
        self._caps: Gen2Capabilities = capabilities_for_product(self._product)
        # Live under-bed light on/off, populated from 45e25103 STATE notifications.
        self._light_on: bool | None = None
        self._light_write_pending = False
        self._light_rgb: tuple[int, int, int] | None = None
        # Brightness byte the app appends to every colour it sends: the last
        # reported one, 0xFF until a report arrives or while the light is off.
        self._light_alpha = 0xFF
        # The last brightness the light showed while on, kept across an off
        # report so Save light default never stores an invented value.
        self._shown_alpha: int | None = None
        self._state_subscription: object | None = None
        self._lock_report = asyncio.Event()
        self._pending_feedback: set[AnyStateKey] = set()
        self._refresh_attempts_left = 0
        self._refresh_command_id: str | None = None
        self._light_power_needs_report = False
        self._unanswered_version_client: BleakClient | None = None
        self._version_replies: dict[bytes, bytes] = {}
        # Index into the model's massage-mode cycle for massage_mode_step().
        self._massage_mode_idx = 0
        # Zones that the bed reported on this connection and no step has moved since.
        self._known_zones: set[str] = set()
        self._mode_reported = asyncio.Event()
        self._split_head = False
        self.apply_layout(entry_data or {})
        _LOGGER.debug(
            "LeggettGen2Controller initialized (product_id=%s, caps=%s)",
            self._advertised_product,
            self._caps,
        )

    def apply_layout(self, data: Mapping[str, object]) -> bool:
        """Apply the saved layout while keeping this controller's connection and state."""
        configured = configured_product_id(data)
        if configured != self._configured_product:
            # A changed configured identity was observed again in Reconfigure.
            # On a new link the fresh advertisement still wins over saved data.
            self._configured_product = configured
            self._product = configured if configured is not None else self._advertised_product
        product = self._product
        caps = capabilities_for_product(product)
        self._configured_split_head_product = (
            configured_split_head_product(data) if data.get(CONF_LEGGETT_GEN2_SPLIT_HEAD) is True else None
        )
        split_head = product is not None and product == self._configured_split_head_product
        previous = self._caps
        changed = caps != previous or split_head != self._split_head
        self._caps = caps
        self._split_head = split_head
        if caps != previous:
            self._invalidate_model_feedback(previous)
        return changed

    async def async_after_connect(self, session: ControllerSession) -> None:
        """Publish the advertised layout and keep it available between commands."""
        if self._coordinator.controller is self and self.client is not None and self.client.is_connected:
            self._coordinator.async_reconcile_capability_entities()

    async def async_apply_saved_layout(self, *, cancel_event: asyncio.Event | None = None) -> bool:
        """Apply the latest layout and refresh any newly available feedback."""
        entry = self._coordinator.entry
        changed = self.apply_layout({**entry.data, **entry.options})
        await self.async_refresh_feedback(cancel_event=cancel_event)
        # Entry saves don't wait for the command lane. Apply the latest
        # layout before dispatch, leaving any new refresh for the next call.
        return self.apply_layout({**entry.data, **entry.options}) or changed

    async def async_refresh_feedback(self, *, cancel_event: asyncio.Event | None = None) -> None:
        """Request missing feedback once in this operation, within the retry limit."""
        command = current_command_context()
        if (
            self._pending_feedback and self._refresh_attempts_left
            and (command is None or command.intent_id != self._refresh_command_id)
            and self._state_subscription is not None
            and (client := self.client) is not None and client.is_connected
        ):
            with contextlib.suppress(BleakError, OSError):
                await self._write_gatt_with_retry(
                    self.control_characteristic_uuid, LeggettGen2Commands.GET_STATE,
                    response=self._write_with_response, expected_client=client,
                    cancel_event=cancel_event or asyncio.Event(), track_command_write=False,
                    write_timeout=_INFO_REPLY_S, on_submit=self._note_state_request,
                )

    def _note_state_request(self) -> None:
        if self._pending_feedback and self._refresh_attempts_left:
            self._refresh_attempts_left -= 1
            command = current_command_context()
            self._refresh_command_id = command.intent_id if command is not None else None

    def _check_saved_layout(self) -> None:
        """Prevent a frame built for a superseded layout from reaching the receiver."""
        if not self._uses_saved_layout:
            return
        from ...coordinator import ChildEntryView

        entry = self._coordinator.entry
        data = entry.data
        if isinstance(entry, ChildEntryView):
            side = data.get(CONF_SIDE)
            saved = entry.paired_child(side) if isinstance(side, str) else None
            if saved is None:
                raise invalid("bed_changed")
            data = {**data, **saved}
        data = {**data, **entry.options}
        split = configured_split_head_product(data) if data.get(CONF_LEGGETT_GEN2_SPLIT_HEAD) is True else None
        if (
            data.get(CONF_BED_TYPE) != BED_TYPE_LEGGETT_GEN2
            or str(data.get(CONF_ADDRESS, "")).upper() != self._coordinator.address.upper()
            or configured_product_id(data) != self._configured_product
            or split != self._configured_split_head_product
        ):
            raise invalid("bed_changed")

    def _check_movement_frame(self) -> None:
        self._check_saved_layout()
        self._check_unlocked()

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        """Check model-specific commands when the BLE writer is ready."""
        await self._write_gatt_with_retry(
            self.control_characteristic_uuid, command, repeat_count=repeat_count,
            repeat_delay_ms=repeat_delay_ms, cancel_event=cancel_event,
            response=self._write_with_response,
            before_write=None if command == LeggettGen2Commands.GET_STATE else self._check_saved_layout,
        )

    @staticmethod
    def _feedback_keys(caps: Gen2Capabilities) -> set[AnyStateKey]:
        keys: set[AnyStateKey] = set()
        if caps.lock:
            keys.add(REMOTE_CONTROL_LOCK)
        if caps.light != "none":
            keys.add(UNDER_BED_LIGHTS_ON)
        if caps.lp_sense != "none":
            keys.add(_LP_SENSE)
        if caps.has_massage:
            keys.update(massage_intensity(zone) for zone in caps.massage_zones)
        if caps.has_massage_wave:
            keys.add(_WAVE_SPEED)
        return keys

    def _invalidate_model_feedback(self, previous: Gen2Capabilities | None = None) -> None:
        """Discard feedback whose capability or interpretation has changed."""
        caps = self._caps
        state = self._coordinator.controller_state
        updates: list[StateUpdate] = []
        supported = self._feedback_keys(caps)
        self._pending_feedback.intersection_update(supported)
        if previous is None:
            # Keep cold startup compatible with receivers that have never
            # reported these fields. A value from an older link is not proof.
            refresh = {key for key in (REMOTE_CONTROL_LOCK, UNDER_BED_LIGHTS_ON) if key in supported and key in state}
        else:
            refresh = {
                key for key in supported - self._feedback_keys(previous)
                if key in (REMOTE_CONTROL_LOCK, UNDER_BED_LIGHTS_ON) or key in state
            }
            if caps.lp_sense != "none" and previous.lp_sense != caps.lp_sense:
                refresh.add(_LP_SENSE)
            if self.supports_light_level_control and (
                previous.light != caps.light or not previous.light_brightness
            ):
                refresh.add(UNDER_BED_LIGHTS_ON)
        if refresh:
            self._pending_feedback.update(refresh)
            self._refresh_attempts_left = _STATE_REFRESH_ATTEMPTS
            self._refresh_command_id = None
        lock_changed = previous is not None and previous.lock != caps.lock
        if not caps.lock or lock_changed or previous is None:
            self._lock_report.clear()
            # A new subscription invalidates older lock feedback. Leave a lock
            # that has never reported alone unless the capability just changed.
            if state.get(REMOTE_CONTROL_LOCK) is not None or (
                (not caps.lock or lock_changed) and REMOTE_CONTROL_LOCK not in state
            ):
                updates.append(REMOTE_CONTROL_LOCK(None))

        if previous is not None and (previous.light != "none") != self.supports_lights:
            self._light_power_needs_report = self.supports_lights
        if previous is None and UNDER_BED_LIGHTS_ON in refresh:
            self._light_power_needs_report = True
        if not self.supports_lights or previous is None and self._light_power_needs_report:
            self._light_on = None
            updates.append(UNDER_BED_LIGHTS_ON(None))
        lamp_changed = previous is not None and previous.light != caps.light
        reset_colour = not self.supports_lights or lamp_changed or previous is None and self._light_power_needs_report
        if reset_colour:
            self._light_rgb = None
            self._light_alpha = 0xFF
            self._shown_alpha = None
            updates.append(UNDER_BED_LIGHTS_RGB(None))
        if not self.supports_light_level_control or reset_colour:
            updates.append(LIGHT_LEVEL(None))

        if caps.lp_sense == "none" or (previous is not None and previous.lp_sense != caps.lp_sense):
            updates.extend((_LP_SENSE(None), _LP_SENSE_STATUS(None)))

        zones = self.massage_intensity_zones
        self._known_zones.intersection_update(zones)
        updates.extend(massage_intensity(zone)(None) for zone in _MASSAGE_CHANNELS if zone not in zones)
        if not caps.has_massage_wave:
            updates.append(_WAVE_SPEED(None))
        if previous is not None and (
            caps.has_massage != previous.has_massage or caps.has_massage_wave != previous.has_massage_wave
        ):
            self._mode_reported.clear()
            self._massage_mode_idx = 0

        self.forward_controller_state_updates(*(
            update for update in updates
            if update.key in (REMOTE_CONTROL_LOCK, UNDER_BED_LIGHTS_ON) or state.get(update.key) is not None
        ))

    @property
    def capability_snapshot_policy(self) -> CapabilitySnapshotPolicy:
        """Allow entity builders to refresh when the saved layout changes."""
        return CapabilitySnapshotPolicy(reconcile_on_persistent_link=True)

    @property
    def has_dynamic_buttons(self) -> bool:
        """Refresh catalog buttons if setup supplies a previously unknown model."""
        return True

    @property
    def execution(self) -> ExecutionCapabilities:
        """The app refreshes held motion every 200 ms, then sends its STOP (#483)."""
        return ExecutionCapabilities(hold="stream")

    @property
    def control_characteristic_uuid(self) -> str:
        """Return the UUID of the control characteristic."""
        return LEGGETT_GEN2_WRITE_CHAR_UUID

    @property
    def manual_disconnect_strands_connection(self) -> bool:
        """Hide manual disconnect: a refused reconnect needs the pairing window."""
        return True

    @property
    def holds_link_after_stalled_reconnect(self) -> bool:
        """Keep the link once a reconnect stalls, so the bed is not stranded."""
        return True

    @property
    def requires_notification_channel(self) -> bool:
        """Subscribe to STATE notifications even with angle sensing disabled.

        They report the light, the massage, the lock and the sensor sensitivity,
        and every model has at least one of these.
        """
        return True

    # Capability properties
    @property
    def supports_preset_zero_g(self) -> bool:
        return False  # Gen2 doesn't support Zero G

    @property
    def supports_preset_anti_snore(self) -> bool:
        return True

    @property
    def supports_lights(self) -> bool:
        """Return True when this model has an under-bed light (per profile)."""
        return self._caps.light != "none"

    @property
    def supports_discrete_light_control(self) -> bool:
        """Return True for any model with a light (on/off via RGBSET/UBL)."""
        return self._caps.light != "none"

    @property
    def supports_light_color_control(self) -> bool:
        """Return True only for RGB (multi-colour) under-bed lights."""
        return self._caps.light == "rgb"

    @property
    def has_dynamic_light_color_modes(self) -> bool:
        return True

    @property
    def supported_color_mode(self) -> str | None:
        if not self.supports_lights:
            return None
        return "rgb" if self.supports_light_color_control else "onoff"

    @property
    def supported_color_modes(self) -> frozenset[str]:
        mode = self.supported_color_mode
        return frozenset({mode}) if mode else frozenset()

    @property
    def unavailable_controller_entity_keys(self) -> tuple[str, ...]:
        keys = super().unavailable_controller_entity_keys
        return keys if self.supports_lights else (*keys, "under_bed_lights")

    @property
    def publishes_rgb_light_state(self) -> bool:
        # The entity must not assume power after STATE has already answered.
        return self.supports_lights

    @property
    def preserves_unknown_rgb_power(self) -> bool:
        return self._caps.light == "single"

    @property
    def supports_explicit_light_on_control(self) -> bool:
        """Return False - the only confirmed on/off primitive is UBL TOGGLE, so we
        don't issue a separate explicit "on"; setting a colour turns RGB lights on."""
        return False

    @property
    def default_light_rgb_color(self) -> tuple[int, int, int] | None:
        """Return default white color for RGB lights."""
        return (255, 255, 255) if self._caps.light == "rgb" else None

    @property
    def supports_memory_presets(self) -> bool:
        """Return True when the model exposes memory positions (per profile)."""
        return self._caps.memory_slots > 0

    @property
    def supports_motor_control(self) -> bool:
        """Return True when the model has at least one actuator."""
        return (
            self._caps.has_head
            or self._caps.has_foot
            or self._caps.has_pillow
            or self._caps.has_lumbar
        )

    @property
    def has_pillow_support(self) -> bool:
        """Return True when the model has a pillow actuator (per profile)."""
        return self._caps.has_pillow

    @property
    def has_lumbar_support(self) -> bool:
        """Return True when the model has a lumbar actuator (per profile)."""
        return self._caps.has_lumbar

    @property
    def memory_slot_count(self) -> int:
        """Return the model's memory slot count (per profile; typically 4)."""
        return self._caps.memory_slots

    @property
    def memory_slot_names(self) -> tuple[str | None, ...]:
        """The app's names for the model's positions, which an owner can save over."""
        return self._caps.memory_names

    @property
    def supports_memory_programming(self) -> bool:
        """Return True when the model exposes memory positions (per profile)."""
        return self._caps.memory_slots > 0

    # The base capability helpers detect overridden methods, so they would report
    # massage/light controls for every Gen2 bed. Gate them on the profile so models
    # without massage or an under-bed light don't get phantom entities.
    @property
    def supports_under_bed_lights(self) -> bool:
        return self._caps.light != "none"

    @property
    def supports_light_toggle_control(self) -> bool:
        return self._caps.light != "none"

    @property
    def supports_head_massage_intensity_step_control(self) -> bool:
        return "head" in self.massage_intensity_zones

    @property
    def supports_foot_massage_intensity_step_control(self) -> bool:
        return "foot" in self.massage_intensity_zones

    @property
    def supports_massage_off_control(self) -> bool:
        return self._caps.has_massage

    @property
    def supports_massage_toggle_control(self) -> bool:
        # The only massage toggle is the wave toggle (WVE TOGGLE), so only expose
        # it on models that actually have wave massage.
        return self._caps.has_massage and self._caps.has_massage_wave

    @property
    def supports_massage_intensity_step_control(self) -> bool:
        return self._caps.has_massage

    @property
    def supports_massage_mode_step_control(self) -> bool:
        return self._caps.has_massage

    # The stateful massage page sets each zone's level, the wave speed, and the
    # lighting page the colour's brightness and the saved default colour.
    @property
    def supports_massage_intensity_control(self) -> bool:
        return self._caps.has_massage and bool(self._caps.massage_zones)

    @property
    def massage_intensity_zones(self) -> list[str]:
        return list(self._caps.massage_zones) if self._caps.has_massage else []

    @property
    def massage_intensity_max(self) -> int:
        return 3

    async def set_massage_intensity(self, zone: str, level: int) -> None:
        if zone not in self.massage_intensity_zones or not 0 <= level <= 3:
            raise self.not_supported(f"{zone} massage level {level}")
        with self.sent_state(massage_intensity(zone)(level)):
            await self.write_command(LeggettGen2Commands.massage_set(_MASSAGE_CHANNELS[zone], level))

    async def set_wave_speed(self, speed: str) -> None:
        if not self._caps.has_massage_wave or speed not in _WAVE_SPEEDS:
            raise self.not_supported(f"wave speed {speed}")
        with self.sent_state(_WAVE_SPEED(speed)):
            await self.write_command(massage_wave_speed(_WAVE_SPEEDS[speed]))

    @property
    def supports_remote_control_lock(self) -> bool:
        return self._caps.lock

    async def set_remote_control_lock(self, enabled: bool) -> None:
        if not self._caps.lock:
            raise self.not_supported("the bed lock")
        client = self.client
        if client is None:
            raise BedNotConnectedError
        cancel = self._coordinator.cancel_command
        state = self._coordinator.controller_state

        def await_report() -> None:
            self._lock_report.clear()
            self.forward_controller_state_updates(REMOTE_CONTROL_LOCK(None))

        await self._write_gatt_with_retry(
            self.control_characteristic_uuid, control_lock(enabled), response=self._write_with_response,
            expected_client=client, before_write=self._check_saved_layout, on_submit=await_report,
        )
        if cancel.is_set() or state.get(REMOTE_CONTROL_LOCK) is enabled:
            return
        self._lock_report.clear()
        await self._write_gatt_with_retry(
            self.control_characteristic_uuid, LeggettGen2Commands.GET_STATE,
            response=self._write_with_response, expected_client=client, track_command_write=False,
        )
        try:
            async with asyncio.timeout(_INFO_REPLY_S):
                await cancellable(self._lock_report.wait(), cancel)
        except TimeoutError as err:
            raise invalid("lp_comfort_lock_unconfirmed") from err
        if self.client is not client or not client.is_connected:
            raise BedNotConnectedError
        if state.get(REMOTE_CONTROL_LOCK) is not enabled:
            raise invalid("lp_comfort_lock_unconfirmed")

    async def set_lp_sense(self, option: str) -> None:
        options = _LP_SENSE_LEVELS.get(self._caps.lp_sense, ())
        if option not in options:
            raise self.not_supported(f"LP Sense {option}")
        index = options.index(option)
        code = (0, 0, 1, 2, 2, 3)[index] if self._caps.lp_sense == "legacy" else index
        with self.sent_state(_LP_SENSE(option)):
            await self.write_command(lp_sense(code))

    @property
    def supports_light_level_control(self) -> bool:
        return self._caps.light_brightness and self._caps.light in ("rgb", "single")

    @property
    def light_level_min(self) -> int:
        return 1

    @property
    def light_level_max(self) -> int:
        return 255

    @property
    def light_color_carries_level(self) -> bool:
        """RGBSET carries the brightness as the colour's alpha byte."""
        return self.supports_light_level_control

    def _shown_rgb(self) -> tuple[int, int, int]:
        """The colour a brightness change keeps: the reported one, else white.

        Black has no brightness, so keeping it would show a dark light as on.
        """
        return self._light_rgb if self._light_rgb and any(self._light_rgb) else (255, 255, 255)

    async def set_light_level(self, level: int) -> None:
        await self._set_light_output(self._shown_rgb(), level)

    async def set_light_color_with_level(self, rgb_color: tuple[int, int, int], level: int) -> None:
        self._require_rgb_light()
        await self._set_light_output(rgb_color, level)

    async def _set_light_output(self, rgb_color: tuple[int, int, int], level: int) -> None:
        if not self.supports_light_level_control:
            raise self.not_supported("light brightness")
        if not 1 <= level <= 255 or not all(0 <= v <= 255 for v in rgb_color):
            raise ValueError(f"Invalid colour {rgb_color} or level {level}")
        with self._showing(on=True, rgb=rgb_color, alpha=level):
            await self.write_command(LeggettGen2Commands.rgb_set(*rgb_color, level))

    @contextlib.contextmanager
    def _showing(
        self, *, on: bool | None, rgb: tuple[int, int, int] | None = None, alpha: int = 0xFF
    ) -> Generator[None]:
        """Show delivered intent only if STATE did not answer during this write."""
        updates = [UNDER_BED_LIGHTS_ON(on)]
        if rgb is not None:
            updates.append(UNDER_BED_LIGHTS_RGB(rgb))
            if self.supports_light_level_control:
                updates.append(LIGHT_LEVEL(alpha))

        def show(delivery: Delivery) -> None:
            if not self._light_write_pending:
                return
            if delivery is Delivery.SENT:
                self._light_on = on
                if rgb is not None:
                    self._light_rgb, self._light_alpha, self._shown_alpha = rgb, alpha, alpha
            elif delivery is Delivery.PARTIAL:
                self._light_on = None
                if rgb is not None:
                    self._shown_alpha = None

        self._light_write_pending = True
        try:
            with self.sent_state(*updates, is_current=lambda: self._light_write_pending), delivered(show):
                yield
        finally:
            self._light_write_pending = False

    async def save_light_default(self) -> None:
        """Save the shown colour and brightness as the light's default (``RGD``)."""
        if self._caps.light not in ("rgb", "single") or self._light_rgb is None or self._shown_alpha is None:
            raise self.not_supported("saving the light default before the light shows a colour")
        await self.write_command(rgb_default(self._light_rgb, self._shown_alpha))

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        specs: list[ControllerSelectSpec] = []
        # The massage page, when the user keeps its controls.
        if self._caps.has_massage and self._caps.has_massage_wave and self._coordinator.has_massage:
            specs.append(_WAVE_SPEED_SELECT)
        if self._caps.lp_sense != "none":
            specs.append(
                ControllerSelectSpec(
                    "leggett_gen2_lp_sense",
                    "leggett_gen2_lp_sense",
                    _LP_SENSE,
                    _LP_SENSE_LEVELS[self._caps.lp_sense],
                    _select_lp_sense,
                )
            )
        return tuple(specs)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        pair = ControllerButtonSpec(
            "leggett_gen2_pair", "Enable pairing mode", _pair_enable,
            config=True, entity_registry_enabled_default=False,
        )
        info = ControllerButtonSpec(
            "leggett_gen2_refresh", "Refresh bed information", _refresh_information,
            diagnostic=True, inspection=True, entity_registry_enabled_default=False,
        )
        if self._caps.light in ("rgb", "single") and (spec := catalog_button(
            "save_light_default", "Save light default", _save_light_default, kind=Kind.LIGHT,
            cancel_movement=False,
        )) is not None:
            return (pair, info, spec)
        return (pair, info)

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        return (ControllerStateBinarySensorSpec(
            _MOVING, _MOVING, _MOVING, "mdi:bed",
            attribute_keys=(_MOVING_TO_MEMORY, _MEMORY_TARGET),
            entity_category=None, entity_registry_enabled_default=True,
        ),)

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        if self._caps.lp_sense == "none":
            return ()
        return (ControllerStateSensorSpec(
            _LP_SENSE_STATUS, _LP_SENSE_STATUS, _LP_SENSE_STATUS, "mdi:motion-sensor",
        ),)

    # Gen2 models head/foot as the primary "back"/"legs" controls; the base's
    # extra "head"/"feet" specs (added at higher motor_count) would be duplicates.
    _PRESENT_SPEC_KEYS = ("back", "legs", "pillow", "lumbar")

    def _present_specs(self) -> dict[str, bool]:
        return {
            "back": self._caps.has_head,
            "legs": self._caps.has_foot,
            "pillow": self._caps.has_pillow,
            "lumbar": self._caps.has_lumbar,
        }

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        """Expose the model's primary actuators and its configured second head."""
        present = self._present_specs()
        primary = tuple(
            spec for spec in super().motor_control_specs
            if present.get(spec.key, False)
        )
        if not self._split_head:
            return primary
        return (
            *primary,
            MotorControlSpec(
                key="second_head",
                translation_key="lp_control_second_head",
                open_fn=lambda ctrl: _gen2(ctrl).move_second_head_up(),
                close_fn=lambda ctrl: _gen2(ctrl).move_second_head_down(),
                stop_fn=lambda ctrl: _gen2(ctrl).move_second_head_stop(),
                available_fn=lambda ctrl: isinstance(ctrl, LeggettGen2Controller) and ctrl._split_head,
            ),
        )

    @property
    def timed_move_owns_release(self) -> bool:
        """Each move releases its actuator on its original BLE connection."""
        return True

    # Motor control methods - Gen2 re-sends the move command every 200 ms while
    # held and sends an explicit per-actuator stop on release (matching the app).
    async def _move_motor_with_stop(
        self, motor: str, command: bytes, stop_command: bytes,
    ) -> None:
        """Execute a movement command and always send a stop at the end."""
        if motor == "second_head":
            self._require_second_head()
        elif not self._present_specs()[motor]:
            raise self.not_supported(f"moving {motor}")
        self._check_unlocked()
        client = self.client
        if client is None:
            raise BedNotConnectedError
        submitted = False

        def note_submission() -> None:
            nonlocal submitted
            submitted = True

        async def release() -> None:
            if not submitted:
                return
            await self._write_gatt_with_retry(
                self.control_characteristic_uuid, stop_command,
                cancel_event=asyncio.Event(), expected_client=client, response=self._write_with_response,
            )

        async with self.releasing(release):
            count = self.leased_hold_refreshes(200) or 25
            await self._write_gatt_with_retry(
                self.control_characteristic_uuid, command, expected_client=client,
                repeat_count=count, repeat_delay_ms=200, wall_clock_pacing=True,
                response=self._write_with_response, settle_write=True, write_timeout=0.5,
                before_write=self._check_movement_frame, on_submit=note_submission,
            )

    def _check_unlocked(self) -> None:
        if not self.supports_remote_control_lock:
            return
        state = self._coordinator.controller_state
        # An explicit None means the lock needs fresh receiver feedback.
        # An absent key preserves startup behavior for a bed that never reports it.
        if REMOTE_CONTROL_LOCK not in state:
            return
        locked = state[REMOTE_CONTROL_LOCK]
        if locked is None:
            raise invalid("lp_comfort_lock_unknown")
        if locked:
            raise invalid("lp_comfort_control_locked")

    async def _stop(self, stop_command: bytes) -> None:
        """Send a stop command (per-actuator or stop-all)."""
        await super().write_command(stop_command, cancel_event=asyncio.Event())

    async def move_head_up(self) -> None:
        """Move head up."""
        await self._move_motor_with_stop(
            "back", LeggettGen2Commands.MOTOR_HEAD_UP, LeggettGen2Commands.MOTOR_HEAD_STOP
        )

    async def move_head_down(self) -> None:
        """Move head down."""
        await self._move_motor_with_stop(
            "back", LeggettGen2Commands.MOTOR_HEAD_DOWN, LeggettGen2Commands.MOTOR_HEAD_STOP
        )

    async def move_head_stop(self) -> None:
        """Stop head motor."""
        await self._stop(LeggettGen2Commands.MOTOR_HEAD_STOP)

    def _require_second_head(self) -> None:
        if not self._split_head:
            raise self.not_supported("a second head")

    async def move_second_head_up(self) -> None:
        await self._move_motor_with_stop(
            "second_head", LeggettGen2Commands.MOTOR_SECOND_HEAD_UP, LeggettGen2Commands.MOTOR_SECOND_HEAD_STOP
        )

    async def move_second_head_down(self) -> None:
        await self._move_motor_with_stop(
            "second_head", LeggettGen2Commands.MOTOR_SECOND_HEAD_DOWN, LeggettGen2Commands.MOTOR_SECOND_HEAD_STOP
        )

    async def move_second_head_stop(self) -> None:
        self._require_second_head()
        await self._stop(LeggettGen2Commands.MOTOR_SECOND_HEAD_STOP)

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
        await self._move_motor_with_stop(
            "legs", LeggettGen2Commands.MOTOR_FEET_UP, LeggettGen2Commands.MOTOR_FEET_STOP
        )

    async def move_legs_down(self) -> None:
        """Move legs down."""
        await self._move_motor_with_stop(
            "legs", LeggettGen2Commands.MOTOR_FEET_DOWN, LeggettGen2Commands.MOTOR_FEET_STOP
        )

    async def move_legs_stop(self) -> None:
        """Stop legs motor."""
        await self._stop(LeggettGen2Commands.MOTOR_FEET_STOP)

    async def move_feet_up(self) -> None:
        """Move feet up."""
        await self.move_legs_up()

    async def move_feet_down(self) -> None:
        """Move feet down."""
        await self.move_legs_down()

    async def move_feet_stop(self) -> None:
        """Stop feet motor."""
        await self.move_legs_stop()

    async def move_pillow_up(self) -> None:
        """Move pillow up."""
        await self._move_motor_with_stop(
            "pillow", LeggettGen2Commands.MOTOR_PILLOW_UP, LeggettGen2Commands.MOTOR_PILLOW_STOP
        )

    async def move_pillow_down(self) -> None:
        """Move pillow down."""
        await self._move_motor_with_stop(
            "pillow", LeggettGen2Commands.MOTOR_PILLOW_DOWN, LeggettGen2Commands.MOTOR_PILLOW_STOP
        )

    async def move_pillow_stop(self) -> None:
        """Stop pillow motor."""
        await self._stop(LeggettGen2Commands.MOTOR_PILLOW_STOP)

    async def move_lumbar_up(self) -> None:
        """Move lumbar up."""
        await self._move_motor_with_stop(
            "lumbar", LeggettGen2Commands.MOTOR_LUMBAR_UP, LeggettGen2Commands.MOTOR_LUMBAR_STOP
        )

    async def move_lumbar_down(self) -> None:
        """Move lumbar down."""
        await self._move_motor_with_stop(
            "lumbar", LeggettGen2Commands.MOTOR_LUMBAR_DOWN, LeggettGen2Commands.MOTOR_LUMBAR_STOP
        )

    async def move_lumbar_stop(self) -> None:
        """Stop lumbar motor."""
        await self._stop(LeggettGen2Commands.MOTOR_LUMBAR_STOP)

    async def stop_all(self) -> None:
        """Stop all motors."""
        await self._stop(LeggettGen2Commands.MOTOR_STOP_ALL)

    # Preset methods
    @property
    def supports_preset_flat(self) -> bool:
        return self._caps.has_flat

    @property
    def retained_entity_keys(self) -> frozenset[tuple[str, str]]:
        return super().retained_entity_keys | self.live_withdrawal_entity_keys

    @property
    def live_withdrawal_entity_keys(self) -> frozenset[tuple[str, str]]:
        """Withdraw unavailable model controls while keeping existing registry rows."""
        return frozenset({
            *(("cover", key) for key in self._PRESENT_SPEC_KEYS),
            ("cover", "second_head"),
            ("light", "under_bed_lights"),
            ("switch", "remote_control_lock"),
            ("number", "light_level"),
            *(("number", f"massage_{zone}_intensity") for zone in _MASSAGE_CHANNELS),
            ("select", f"controller_select_{_WAVE_SPEED_SELECT.key}"),
            ("select", f"controller_select_{_LP_SENSE}"),
            ("sensor", _LP_SENSE_STATUS),
            ("button", "preset_flat"),
            ("button", "save_light_default"),
            *(("button", f"{action}_memory_{slot}") for action in ("preset", "program") for slot in range(1, 5)),
            ("button", "massage_mode_step"),
            *(("button", f"massage_all_{action}") for action in ("off", "toggle", "up", "down")),
            *(("button", f"massage_{zone}_{action}") for zone in _MASSAGE_CHANNELS for action in ("up", "down")),
        })

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return ("flat",) if self.supports_preset_flat else ()

    async def hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.held_control_options:
            raise self.not_supported(f"holding {control}")
        await self._activate_position(LeggettGen2Commands.PRESET_FLAT, duration_ms)

    async def recall_memory(self, slot: int, *, hold_ms: int) -> None:
        await self._activate_position(self._memory_command(slot), hold_ms)

    def validate_memory_recall(self, memory_num: int) -> None:
        super().validate_memory_recall(memory_num)
        self._check_unlocked()

    def validate_memory_programming(self, memory_num: int) -> None:
        self._check_unlocked()

    def command_capabilities_require_live(self, action: str) -> bool:
        return action == "memory" and self._caps.lock

    @property
    def command_capability_session(self) -> object | None:
        client = self.client
        return client if client is not None and client.is_connected else None

    def validate_button_press(self, key: str) -> None:
        super().validate_button_press(key)
        if key.startswith(("preset_", "program_memory_")):
            self._check_unlocked()

    async def _activate_position(self, command: bytes, duration_ms: int) -> None:
        self._check_unlocked()
        if duration_ms < _PRESET_HOLD_S * 1000:
            return
        client = self.client
        if client is None:
            raise BedNotConnectedError
        cancel = self._coordinator.cancel_command
        await cancellable(asyncio.sleep(_PRESET_HOLD_S), cancel)
        if not cancel.is_set():
            await self._write_position(command, client)

    async def _write_position(self, command: bytes, client: BleakClient | None = None) -> None:
        self._check_unlocked()
        client = client if client is not None else self.client
        if client is None:
            raise BedNotConnectedError
        await self._write_gatt_with_retry(
            self.control_characteristic_uuid, command, response=self._write_with_response,
            expected_client=client, before_write=self._check_movement_frame,
        )

    async def preset_flat(self) -> None:
        """Go to flat position. The app sends a position once, and the bed runs on by itself."""
        if not self.supports_preset_flat:
            raise self.not_supported("the Flat preset")
        await self._write_position(LeggettGen2Commands.PRESET_FLAT)

    async def preset_memory(self, memory_num: int) -> None:
        """Go to memory preset."""
        await self._write_position(self._memory_command(memory_num))

    def _memory_command(self, memory_num: int) -> bytes:
        commands = {
            1: LeggettGen2Commands.PRESET_UNWIND,
            2: LeggettGen2Commands.PRESET_SLEEP,
            3: LeggettGen2Commands.PRESET_WAKE_UP,
            4: LeggettGen2Commands.PRESET_RELAX,
        }
        if memory_num > self.memory_slot_count or not (command := commands.get(memory_num)):
            raise self.not_supported(f"memory preset {memory_num}")
        return command

    async def program_memory(self, memory_num: int) -> None:
        """Program current position to memory."""
        commands = {
            1: LeggettGen2Commands.PROGRAM_UNWIND,
            2: LeggettGen2Commands.PROGRAM_SLEEP,
            3: LeggettGen2Commands.PROGRAM_WAKE_UP,
            4: LeggettGen2Commands.PROGRAM_RELAX,
        }
        if memory_num > self.memory_slot_count or not (command := commands.get(memory_num)):
            raise self.not_supported(f"saving memory preset {memory_num}")
        await self._write_position(command)

    async def preset_zero_g(self) -> None:
        """Go to zero gravity position (not supported on Gen2)."""
        raise self.not_supported("the Zero G preset")

    async def preset_anti_snore(self) -> None:
        """Go to anti-snore position."""
        await self._write_position(LeggettGen2Commands.PRESET_ANTI_SNORE)

    async def _toggle_light(self, target: bool | None) -> None:
        async with self.ble_lock:
            self._check_saved_layout()
            if not self.supports_lights:
                raise self.not_supported("controlling the light")
            if target is not None:
                if self._light_power_needs_report:
                    raise invalid("light_state_unknown")
                if self._light_on is target:
                    return
            elif self._light_on is not None:
                target = not self._light_on
            with self._showing(on=target):
                await self._write_gatt_with_retry(
                    self.control_characteristic_uuid, LeggettGen2Commands.LIGHT_TOGGLE,
                    response=self._write_with_response, lane_reserved=True,
                )

    async def lights_toggle(self) -> None:
        await self._toggle_light(None)

    async def lights_on(self) -> None:
        await self._toggle_light(True)

    async def lights_off(self) -> None:
        await self._toggle_light(False)

    def _require_rgb_light(self) -> None:
        if not self.supports_light_color_control:
            raise self.not_supported("RGB light colour")

    async def set_light_color(self, rgb_color: tuple[int, int, int]) -> None:
        """Set the under-bed light colour using the RGBSET command.

        This is also the RGB turn-on path (the light entity calls it without a
        separate lights_on), so reflect that the light is now on in the cache —
        otherwise a following lights_off() would hit the off-guard and no-op.

        The colour keeps the light's current brightness, as the app's colour
        picker does; a brightness of zero becomes full, as it does there.
        """
        self._require_rgb_light()
        r, g, b = rgb_color
        if not all(0 <= v <= 255 for v in (r, g, b)):
            raise ValueError(f"RGB values must be 0-255, got {rgb_color}")
        alpha = self._light_alpha or 0xFF
        with self._showing(on=any(rgb_color), rgb=rgb_color, alpha=alpha):
            await self.write_command(LeggettGen2Commands.rgb_set(r, g, b, alpha))

    # ---- Live state from 45e25103 STATE notifications -----------------------
    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        """Subscribe to the STATE characteristic.

        The position callback is unused (Gen2 reports no motor angle); we parse the
        state ourselves and publish it as controller state.
        """
        client = self.client
        if client is None or not client.is_connected:
            raise ConnectionError("Not connected to bed")
        if self._state_subscription is None:
            self._invalidate_model_feedback()
            subscription = self._state_subscription = object()

            def receive(sender: object, data: bytearray) -> None:
                if self._state_subscription is subscription and self.client is client and client.is_connected:
                    self._handle_state_notification(sender, data)

            try:
                async with self._ble_lock:
                    await client.start_notify(
                        LEGGETT_GEN2_READ_CHAR_UUID, receive
                    )
            except (BleakError, TimeoutError):
                self._state_subscription = None
                # Without a light, a failure costs only the reported settings.
                if self._caps.light != "none" or not client.is_connected:
                    raise
                _LOGGER.warning(
                    "%s did not accept the state subscription, so its settings are not shown",
                    self._coordinator.address,
                )
                return
            _LOGGER.debug("Started Gen2 STATE notifications for %s", self._coordinator.address)
            # Proactively request current state so light on/off is resolved before
            # any user action — otherwise a toggle issued while state is unknown
            # could invert the light (issue #385 review). Best-effort.
            with contextlib.suppress(Exception):
                self._note_state_request()
                await self.write_command(LeggettGen2Commands.GET_STATE)

    async def stop_notify(self) -> None:
        """Unsubscribe from the STATE characteristic."""
        client = self.client
        subscribed = self._state_subscription is not None
        self._state_subscription = None
        if client is not None and client.is_connected and subscribed:
            with contextlib.suppress(Exception):
                async with self._ble_lock:
                    await client.stop_notify(LEGGETT_GEN2_READ_CHAR_UUID)

    def on_disconnect(self) -> None:
        self._state_subscription = None
        self._unanswered_version_client = None
        if _MOVING in self._coordinator.controller_state:
            self.forward_controller_state_updates(_MOVING(None), _MOVING_TO_MEMORY(None), _MEMORY_TARGET(None))

    async def refresh_information(self) -> None:
        """Read a fresh state and the missing versions, in the app's query order."""
        await self.write_command(LeggettGen2Commands.GET_STATE)
        client = self.client
        reply_char = client.services.get_characteristic(LP_CONTROL_RESPONSE_UUID) if client else None
        if client is None or reply_char is None or self._unanswered_version_client is client:
            return

        reply: asyncio.Future[bytes] | None = None

        def receive(_sender: object, data: bytearray) -> None:
            if self.client is client and client.is_connected:
                value = bytes(data)
                self.forward_raw_notification(LP_CONTROL_RESPONSE_UUID, value)
                if reply is not None and not reply.done():
                    reply.set_result(value)

        def mark_unanswered() -> None:
            # Replies carry no query identifier. A late reply would be
            # indistinguishable from the next version on this link.
            self._unanswered_version_client = client

        async with self.ble_lock:
            await client.start_notify(LP_CONTROL_RESPONSE_UUID, receive)
        try:
            for frame in (LP_STM_VERSION, LP_ESP_VERSION):
                if frame in self._version_replies:
                    continue
                reply = asyncio.get_running_loop().create_future()
                try:
                    async with asyncio.timeout(_INFO_REPLY_S):
                        await self._write_gatt_with_retry(
                            self.control_characteristic_uuid, frame, expected_client=client,
                            response=self._write_with_response, on_submit=mark_unanswered,
                        )
                        self._version_replies[frame] = await reply
                        self._unanswered_version_client = None
                except TimeoutError:
                    break
        finally:
            reply = None
            if self.client is client and client.is_connected:
                async with self.ble_lock:
                    await client.stop_notify(LP_CONTROL_RESPONSE_UUID)

    @property
    def protocol_diagnostics(self) -> dict[str, Any]:
        mode = self._caps.stop_mode
        if (stm := self._version_replies.get(LP_STM_VERSION)) and (esp := self._version_replies.get(LP_ESP_VERSION)):
            if lp_control_stop_uses_fixed_mode(stm, esp):
                mode = "fixed"
        return {
            "stm_version": self._version_replies.get(LP_STM_VERSION, b"").decode(errors="replace"),
            "esp_version": self._version_replies.get(LP_ESP_VERSION, b"").decode(errors="replace"),
            "dashboard_stop_mode": mode,
        }

    def _handle_state_notification(self, _sender: Any, data: bytearray) -> None:
        """Publish what a Gen2 STATE frame reports, as the app's StateChangeParser reads it."""
        self.forward_raw_notification(LEGGETT_GEN2_READ_CHAR_UUID, bytes(data))
        updates = [
            *self._reported_massage(data),
            *self._reported_settings(data),
            *self._reported_light(data),
        ]
        if (movement := lp_control_motion(data)) is not None:
            moving, recalling, target = movement
            updates.extend((_MOVING(moving), _MOVING_TO_MEMORY(recalling), _MEMORY_TARGET(target if recalling else None)))
        if updates:
            self._pending_feedback.difference_update(update.key for update in updates)
            self.forward_controller_state_updates(*updates)

    def _reported_massage(self, data: bytearray) -> list[StateUpdate]:
        """Bytes 2 and 3 are the head and foot levels, byte 0 the wave speed and the mode."""
        if len(data) <= 3 or not self._caps.has_massage:
            return []
        # Bit 6 says that a zone's byte holds a level.
        reported = {
            zone: data[2 + channel]
            for zone, channel in _MASSAGE_CHANNELS.items()
            if data[2 + channel] & 0x40
        }
        if not reported:
            return []
        zones = set(self.massage_intensity_zones)
        self._known_zones.update(reported.keys() & zones)
        updates: list[StateUpdate] = [
            massage_intensity(zone)(lp_comfort_massage_level(value))
            for zone, value in reported.items()
            if zone in zones
        ]
        if (mode := data[0] & 0x0F) in (modes := self._massage_modes()):
            self._massage_mode_idx = modes.index(mode)
            self._mode_reported.set()
        speeds = {code: speed for speed, code in _WAVE_SPEEDS.items()}
        if self._caps.has_massage_wave and (speed := speeds.get(data[0] >> 4)) is not None:
            updates.append(_WAVE_SPEED(speed))
        return updates

    def _reported_settings(self, data: bytearray) -> list[StateUpdate]:
        """Byte 12 is the lock (bit 7) and the sensor sensitivity (low four bits)."""
        if len(data) <= 12:
            return []
        updates: list[StateUpdate] = []
        if self._caps.lock:
            self._lock_report.set()
            updates.append(REMOTE_CONTROL_LOCK(bool(data[12] & 0x80)))
        if options := _LP_SENSE_REPORTED.get(self._caps.lp_sense):
            code = data[12] & 0x0F
            updates.extend((_LP_SENSE(options[code] if code < len(options) else "off"), _LP_SENSE_STATUS(lp_control_sense_status(data))))
        return updates

    def _reported_light(self, data: bytearray) -> list[StateUpdate]:
        """Byte 6 is the light's OperatingMode (0x01 = constant colour, 0x04 = off).

        Bytes 7 to 10 are its red, green, blue and alpha. Any other mode says
        nothing about the light.
        """
        updates: list[StateUpdate] = []
        if len(data) <= 10 or self._caps.light == "none":
            return updates
        mode = data[6]
        if mode == 0x01:
            light_on = True
            if (
                self.supports_light_level_control
                and self._coordinator.controller_state.get(LIGHT_LEVEL) != data[10]
            ):
                updates.append(LIGHT_LEVEL(data[10]))
            self._light_alpha = self._shown_alpha = data[10]
            rgb = (data[7], data[8], data[9])
            if rgb != self._light_rgb:
                self._light_rgb = rgb
                updates.append(UNDER_BED_LIGHTS_RGB(rgb))
        elif mode == 0x04:
            light_on = False
            self._light_alpha = 0xFF
        else:
            return updates
        self._light_power_needs_report = False
        if self._light_write_pending or light_on != self._light_on or UNDER_BED_LIGHTS_ON in self._pending_feedback:
            self._light_write_pending = False
            self._light_on = light_on
            updates.append(UNDER_BED_LIGHTS_ON(light_on))
        return updates

    # Massage methods. VII raises or lowers a level, MVI sets it.
    async def massage_off(self) -> None:
        """Set every channel to 0 and the mode back to always-on, as the app does.

        A Stop meanwhile only skips the pauses, or the other channels would massage on.
        """
        if not self.supports_massage_off_control:
            raise self.not_supported("massage")
        finish = asyncio.Event()

        async def off() -> None:
            with command_frames_counted():
                await self._set_massage_levels(0, finish)
                await self._massage_pause(_MASSAGE_MODE_GAP_S, finish)
                await self._set_massage_mode(LeggettGen2Commands.MODE_ALWAYS_ON, finish)

        await settled_within(off(), _MASSAGE_OFF_FINISH_S)

    async def _massage_pause(self, seconds: float, finish: asyncio.Event | None = None) -> None:
        cancel = self._coordinator.cancel_command
        if finish is None:
            await cancellable(asyncio.sleep(seconds), cancel)
            return
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(seconds):
                await cancel.wait()

    async def _set_massage_levels(self, level: int, finish: asyncio.Event | None = None) -> None:
        for channel in (0, 1, 2, 3):
            if channel:
                await self._massage_pause(_MASSAGE_LEVEL_GAP_S, finish)
            zone = _ZONES_BY_CHANNEL.get(channel)
            shown = zone in self.massage_intensity_zones
            with self.sent_state(*((massage_intensity(zone)(level),) if zone and shown else ())):
                await self.write_command(
                    LeggettGen2Commands.massage_set(channel, level), cancel_event=finish
                )

    async def _set_massage_mode(self, mode: int, finish: asyncio.Event | None = None) -> None:
        def sent(delivery: Delivery) -> None:
            if delivery is Delivery.SENT:
                self._massage_mode_idx = self._massage_modes().index(mode)

        with delivered(sent):
            await self.write_command(LeggettGen2Commands.massage_mode(mode), cancel_event=finish)

    @contextlib.contextmanager
    def _stepped(self, *zones: str) -> Generator[None]:
        """A relative step leaves a zone's level unknown until the bed reports it."""
        active_zones = self.massage_intensity_zones
        if not any(zone in active_zones for zone in zones):
            raise self.not_supported("adjusting massage intensity")
        self._known_zones.difference_update(zones)
        with contextlib.ExitStack() as steps:
            for zone in zones:
                if zone in active_zones:
                    steps.enter_context(
                        self.sent_state(
                            massage_intensity(zone)(None),
                            is_current=lambda zone=zone: zone not in self._known_zones,
                        )
                    )
            yield

    async def massage_head_up(self) -> None:
        """Increase head massage intensity (relative)."""
        with self._stepped("head"):
            await self.write_command(LeggettGen2Commands.MASSAGE_HEAD_UP)

    async def massage_head_down(self) -> None:
        """Decrease head massage intensity (relative)."""
        with self._stepped("head"):
            await self.write_command(LeggettGen2Commands.MASSAGE_HEAD_DOWN)

    async def massage_foot_up(self) -> None:
        """Increase foot massage intensity (relative)."""
        with self._stepped("foot"):
            await self.write_command(LeggettGen2Commands.MASSAGE_FOOT_UP)

    async def massage_foot_down(self) -> None:
        """Decrease foot massage intensity (relative)."""
        with self._stepped("foot"):
            await self.write_command(LeggettGen2Commands.MASSAGE_FOOT_DOWN)

    async def massage_toggle(self) -> None:
        """Toggle the wave massage mode (the only Gen2 massage toggle)."""
        if not self.supports_massage_toggle_control:
            raise self.not_supported("wave massage")
        await self.write_command(LeggettGen2Commands.WAVE_TOGGLE)

    async def massage_intensity_up(self) -> None:
        """Raise overall (all-channel) massage intensity."""
        with self._stepped("head", "foot"):
            await self.write_command(LeggettGen2Commands.MASSAGE_ALL_UP)

    async def massage_intensity_down(self) -> None:
        """Lower overall (all-channel) massage intensity."""
        with self._stepped("head", "foot"):
            await self.write_command(LeggettGen2Commands.MASSAGE_ALL_DOWN)

    def _massage_modes(self) -> tuple[int, ...]:
        """Massage modes to cycle for this model (wave only if supported)."""
        modes: list[int] = []
        if self._caps.has_massage_wave:
            modes.append(LeggettGen2Commands.MODE_WAVE)
        modes += [LeggettGen2Commands.MODE_PULSE, LeggettGen2Commands.MODE_ALWAYS_ON]
        return tuple(modes)

    async def massage_mode_step(self) -> None:
        """Step to the next massage mode (MMODE), cycling the model's modes."""
        if not self.supports_massage_mode_step_control:
            raise self.not_supported("massage modes")
        if self._state_subscription is not None and not self._mode_reported.is_set():
            # A press that opened the link can be faster than the bed's report.
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(_MODE_REPORT_WAIT_S):
                    await cancellable(
                        self._mode_reported.wait(), self._coordinator.cancel_command
                    )
            self._mode_reported.set()
        modes = self._massage_modes()
        mode = modes[(self._massage_mode_idx + 1) % len(modes)]
        levels = self._coordinator.controller_state
        if all(
            zone in self._known_zones and levels.get(massage_intensity(zone)) == 0
            for zone in self.massage_intensity_zones
        ):
            # A mode alone does nothing on a still bed, so the app starts it at medium first.
            await self._set_massage_levels(2)
            await self._massage_pause(_MASSAGE_MODE_GAP_S)
        await self._set_massage_mode(mode)


async def build_controller(ctx: BuildContext) -> LeggettGen2Controller:
    """Build the controller with the advertised product data."""
    return LeggettGen2Controller(
        ctx.coordinator,
        manufacturer_data=ctx.manufacturer_data,
        entry_data=ctx.data if ctx.bed_type == BED_TYPE_LEGGETT_GEN2 else None,
    )


async def build_leggett_platt(ctx: BuildContext) -> BedController:
    """Build the controller for the model the factory found on the connected bed."""
    if ctx.variant == LEGGETT_VARIANT_MLRM:
        await ctx.preload("leggett.wilinke")
        from .wilinke import LeggettWilinkeController

        _LOGGER.debug("Using the MlRM Leggett & Platt model")
        return LeggettWilinkeController(ctx.coordinator)
    _LOGGER.debug("Using the Gen2 Leggett & Platt model")
    return await build_controller(ctx)


def _gen2(controller: BedController) -> LeggettGen2Controller:
    return require_controller(controller, LeggettGen2Controller)


async def _select_wave_speed(controller: BedController, option: str) -> None:
    await _gen2(controller).set_wave_speed(option)


async def _select_lp_sense(controller: BedController, option: str) -> None:
    await _gen2(controller).set_lp_sense(option)


async def _save_light_default(controller: BedController) -> None:
    await _gen2(controller).save_light_default()


async def _pair_enable(controller: BedController) -> None:
    await controller.write_command(LP_PAIR_ENABLE)


async def _refresh_information(controller: BedController) -> None:
    await _gen2(controller).refresh_information()


_WAVE_SPEED_SELECT: Final = ControllerSelectSpec(
    "leggett_gen2_wave_speed",
    "leggett_gen2_wave_speed",
    _WAVE_SPEED,
    tuple(_WAVE_SPEEDS),
    _select_wave_speed,
    card=CARD_MASSAGE,
)

