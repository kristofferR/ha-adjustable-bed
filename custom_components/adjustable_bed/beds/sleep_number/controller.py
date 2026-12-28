"""Sleep Number Climate 360 / FlexFit controller.

This implements Select Comfort's Fuzion "bamkey" BLE protocol used by the
SleepIQ app. Commands are UTF-8 text wrapped in the app's `fUzIoN` blob framing
and sent to the BamKey characteristic. After bonding, Auth supplies a session
UUID. Matching UUID notifications trigger reads of the framed command response.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import struct
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Final, cast

from bleak.exc import BleakError
from homeassistant.const import EntityCategory

from ...card import CARD_LIGHTING
from ...codec import sleepiq as codec
from ...command_scheduler import (
    note_frame_skipped,
    note_frame_written,
    note_release_failed,
    note_write_not_counted,
)
from ...const import (
    SLEEP_NUMBER_AUTH_CHAR_UUID,
    SLEEP_NUMBER_BAMKEY_CHAR_UUID,
    SLEEP_NUMBER_BULK_CHAR_UUID,
    SLEEP_NUMBER_TRANSFER_INFO_CHAR_UUID,
    SLEEP_NUMBER_VARIANT_LEFT,
    SLEEP_NUMBER_VARIANT_RIGHT,
    VARIANT_AUTO,
)
from ...controller_state import StateKey, StateUpdate, sided, sided_updates
from ...errors import failed
from ...profiles.sleepiq import FUZION
from ...state_keys import (
    BED_PRESENCE,
    BED_PRESENCE_SIDE,
    FOOTWARMING_HVAC_MODE,
    FOOTWARMING_LEVEL,
    FOOTWARMING_PRESENT,
    FOOTWARMING_PRESET,
    FOOTWARMING_REMAINING_TIME_MINUTES,
    FOOTWARMING_TIMER_OPTION,
    FOOTWARMING_TOTAL_REMAINING_TIME_MINUTES,
    LIGHT_LEVEL,
    LIGHT_TIMER_MINUTES,
    LIGHT_TIMER_OPTION,
    SLEEP_NUMBER,
    SLEEP_NUMBER_SIDE,
    THERMAL_BACKEND,
    THERMAL_HVAC_MODE,
    THERMAL_MODE,
    THERMAL_PRESENT,
    THERMAL_PRESET,
    THERMAL_REMAINING_TIME_MINUTES,
    THERMAL_RESUME_PRESET_COOL,
    THERMAL_RESUME_PRESET_HEAT,
    THERMAL_SUPPORTS_HEATING,
    THERMAL_TIMER_OPTION,
    UNDER_BED_LIGHTS_ON,
)
from ..base import BedController, require_controller
from ..builder import BuildContext
from ..cancellation import cancellable, settled
from ..catalog_buttons import Kind, catalog_button
from ..entity_specs import (
    POSITION_UNIT_PERCENT,
    ControllerButtonSpec,
    ControllerSelectSpec,
    ControllerSwitchSpec,
    MotorControlSpec,
    PositionNumberSpec,
    build_position_number_spec,
)
from .auth import async_read_sleep_number_session
from .commands import (
    COMMANDS,
    SleepNumberActions,
    combine_temperature_programs,
    format_command,
    parse_response,
)
from .entities import action
from .link import ReplyTimeout, SleepIQLink, finish_frame
from .state_keys import AUTO_LIGHT, AUTO_LIGHT_LEVEL, PRIVACY, RESPONSIVE_AIR

if TYPE_CHECKING:
    from bleak import BleakClient

    from ...coordinator import AdjustableBedCoordinator
    from ..lifecycle import ControllerSession

_LOGGER = logging.getLogger(__name__)

_BAMKEY_RESPONSE_TIMEOUT = 7.128
_BAMKEY_BLOB_PREAMBLE = b"fUzIoN"
_BAMKEY_BLOB_HEADER_LENGTH = len(_BAMKEY_BLOB_PREAMBLE) + 4
_BAMKEY_BLOB_MIN_LENGTH = _BAMKEY_BLOB_HEADER_LENGTH + 4
# Time-to-live for the cached bed presence result. Multiple binary sensors
# (legacy + per-side) all poll independently via Home Assistant's entity
# update cycle, but `read_bed_presence` already refreshes both sides in one
# BAMG query. The TTL deduplicates rapid follow-up polls so we never run the
# same BLE query more than once per cycle.
_BED_PRESENCE_POLL_TTL_SECONDS = 5.0
_SLEEP_NUMBER_MIN_POSITION = 0
_SLEEP_NUMBER_MAX_POSITION = 100
# SleepIQ FuzionFlexFitCapability waits one second between movement checks.
_MOVEMENT_POLL_INTERVAL_SECONDS = 1.0
_MICRO_MOVEMENT_POLL_INTERVAL_SECONDS = 0.333
_HOMING_POLL_INTERVAL_SECONDS = 0.3
# Integration safeguard, not a hardware movement deadline.
_MOVEMENT_FEEDBACK_TIMEOUT_SECONDS = 90.0
_MOVEMENT_COMMANDS = frozenset({"ACTS", "ASTM", "ACSP", "ASTP", "ACHS"})
_STOP_COMMANDS = frozenset({"ACHA", "ACCP", "PSNI"})
_PREPARATION_KEYS = frozenset(
    spec.key for name, spec in COMMANDS.items() if name.startswith(("get", "routine_"))
) | {"ACHA", "PSNI", "BAMG"}
_SLEEP_NUMBER_SLEEP_SETTING_MIN = 5
_SLEEP_NUMBER_SLEEP_SETTING_MAX = 100
_SLEEP_NUMBER_SLEEP_SETTING_STEP = 5
_SLEEP_NUMBER_LIGHT_TIMER_OPTIONS = (0, 15, 30, 45, 60, 120, 180)
_SLEEP_NUMBER_DEFAULT_LIGHT_TIMER_MINUTES = 15
# Thermal timer options match the SleepIQ app's FuzionCoolingCapability and
# FuzionCoreTemperatureCapability: 30 min through 10 hours.
_SLEEP_NUMBER_THERMAL_TIMER_OPTIONS = (30, 60, 120, 180, 240, 300, 360, 420, 480, 540, 600)
# Footwarming caps at 6 hours per the SleepIQ app's FuzionFootwarmingCapability.
_SLEEP_NUMBER_FOOTWARMING_TIMER_OPTIONS = (30, 60, 120, 180, 240, 300, 360)
_SLEEP_NUMBER_DEFAULT_THERMAL_TIMER_MINUTES = 120
_SLEEP_NUMBER_BED_PRESENCE_QUERY_SIDES = (
    SLEEP_NUMBER_VARIANT_LEFT,
    SLEEP_NUMBER_VARIANT_RIGHT,
)
_SLEEP_NUMBER_LIGHT_LEVEL_TO_VALUE = {
    "off": 0,
    "low": 1,
    "medium": 2,
    "high": 3,
}
_SLEEP_NUMBER_LIGHT_VALUE_TO_LEVEL = {
    value: key for key, value in _SLEEP_NUMBER_LIGHT_LEVEL_TO_VALUE.items()
}
_SLEEP_NUMBER_FOOTWARMING_LEVELS = ("low", "medium", "high")
_AUTO_LIGHT_LEVELS = ("low", "medium", "high")
_AUTO_LIGHT_ENABLED = "underbed_light_auto_mode_enable_status"
_AUTO_LIGHT_INTENSITY = "underbed_light_auto_mode_intensity_level"
_SLEEP_NUMBER_DEFAULT_FOOTWARMING_LEVEL = "low"

# Backends for the unified thermal climate entity.
_THERMAL_BACKEND_HEIDI = "heidi"  # Core Temperature Module (THMS) — heat + cool
_THERMAL_BACKEND_FROSTY = "frosty"  # Cooling Module (CLMS) — cool only

# Frosty (Cooling Module) supports cooling only, 3 presets + off.
# Authoritative source: com.selectcomfort.bedcontrolframework.cache.thermal.cooling.a$b
_FROSTY_COOLING_PRESET_TO_MODE = {
    "low": "cooling_pull_low",
    "medium": "cooling_pull_med",
    "high": "cooling_pull_high",
}
_FROSTY_MODE_TO_COOLING_PRESET = {
    mode: preset for preset, mode in _FROSTY_COOLING_PRESET_TO_MODE.items()
}

# Heidi (Core Temperature Module) supports cooling AND heating, including a
# SPECIAL_HIGH_COOLING "boost" mode.
# Authoritative source: com.selectcomfort.bedcontrolframework.cache.thermal.core.a$b
_HEIDI_COOLING_PRESET_TO_MODE = {
    "low": "cooling_pull_low",
    "medium": "cooling_pull_med",
    "high": "cooling_pull_high",
    "boost": "cooling_push_high",
}
_HEIDI_MODE_TO_COOLING_PRESET = {
    mode: preset for preset, mode in _HEIDI_COOLING_PRESET_TO_MODE.items()
}
_HEIDI_HEATING_PRESET_TO_MODE = {
    "low": "heating_push_low",
    "medium": "heating_push_med",
    "high": "heating_push_high",
}
_HEIDI_MODE_TO_HEATING_PRESET = {
    mode: preset for preset, mode in _HEIDI_HEATING_PRESET_TO_MODE.items()
}
_HEIDI_COOLING_MODES = frozenset(_HEIDI_COOLING_PRESET_TO_MODE.values())
_HEIDI_HEATING_MODES = frozenset(_HEIDI_HEATING_PRESET_TO_MODE.values())

# HVAC modes used by the unified thermal climate entity.
_THERMAL_HVAC_OFF = "off"
_THERMAL_HVAC_COOL = "cool"
_THERMAL_HVAC_HEAT = "heat"


@dataclass(slots=True)
class _FootwarmingSideState:
    """Cached footwarming state for one Sleep Number side."""

    present: bool = False
    level: str = "off"
    timer_minutes: int = _SLEEP_NUMBER_DEFAULT_THERMAL_TIMER_MINUTES
    remaining_minutes: int = 0
    total_remaining_minutes: int = 0
    last_active_level: str = _SLEEP_NUMBER_DEFAULT_FOOTWARMING_LEVEL


@dataclass(slots=True)
class _FrostySideState:
    """Cached Frosty state for one Sleep Number side."""

    present: bool = False
    mode: str = "off"
    timer_minutes: int = _SLEEP_NUMBER_DEFAULT_THERMAL_TIMER_MINUTES
    remaining_minutes: int = 0
    last_active_preset: str = "low"


@dataclass(slots=True)
class _HeidiSideState:
    """Cached Heidi state for one Sleep Number side."""

    present: bool = False
    mode: str = "off"
    timer_minutes: int = _SLEEP_NUMBER_DEFAULT_THERMAL_TIMER_MINUTES
    remaining_minutes: int = 0
    last_active_hvac: str = _THERMAL_HVAC_COOL
    last_active_heating_preset: str = "low"
    last_active_cooling_preset: str = "low"


CONFIGURATION: Final = StateKey[dict[str, object]]("sleep_number_configuration")
ADJUSTING: Final = StateKey[bool]("sleep_number_adjusting")
AMBIENT: Final = StateKey[object]("sleep_number_ambient")


@dataclass(frozen=True, slots=True)
class _ModuleKeys:
    """Legacy keys of one thermal module, published for the configured side."""

    present: StateKey[bool]
    hvac_mode: StateKey[str]
    preset: StateKey[str | None]
    mode: StateKey[str]
    remaining_time_minutes: StateKey[int]
    timer_option: StateKey[str]

    @classmethod
    def named(cls, module: str) -> _ModuleKeys:
        return cls(
            StateKey[bool](f"{module}_present"),
            StateKey[str](f"{module}_hvac_mode"),
            StateKey[str | None](f"{module}_preset"),
            StateKey[str](f"{module}_mode"),
            StateKey[int](f"{module}_remaining_time_minutes"),
            StateKey[str](f"{module}_timer_option"),
        )


FROSTY: Final = _ModuleKeys.named("frosty")
HEIDI: Final = _ModuleKeys.named("heidi")


class BamkeyNotSupportedError(ValueError):
    """Raised when the bed firmware reports a bamkey as unknown (``FAIL:0``).

    This is the only failure mode that means "feature absent" — other
    ``ValueError`` subclasses (malformed payload, generic protocol errors,
    CRC failures, etc.) are transient protocol errors that should NOT be
    interpreted as a permanent absence and should bubble up so that the
    connect cycle can retry on the next attempt.
    """


class SleepNumberCommands:
    """Fuzion bamkey command names used by Adjustable Bed support."""

    MULTIPLE_BAMKEYS_VIA_JSON = "BAMG"
    GET_ACTUATOR_POSITION = "ACTG"
    SET_ACTUATOR_TARGET_POSITION = "ACTS"
    HALT_ALL_ACTUATORS = "ACHA"
    SET_TARGET_PRESET = "ACSP"
    GET_BED_PRESENCE = "LBPG"
    GET_UNDERBED_LIGHT_SETTINGS = "UBLG"
    SET_UNDERBED_LIGHT_SETTINGS = "UBLS"
    # PSNS is "Start Sleep Number Adjustment" in the SleepIQ app: it takes a
    # target firmness and the bed pumps air asynchronously. We use it as a
    # target setter; SNCG reports adjustment status and PSNI interrupts it.
    START_SLEEP_NUMBER_ADJUSTMENT = "PSNS"
    GET_FOOTWARMING_PRESENCE = "FWPG"
    GET_FOOTWARMING_SETTINGS = "FWTG"
    SET_FOOTWARMING_SETTINGS = "FWTS"
    # Frosty = Cooling Module (cooling only).
    GET_FROSTY_PRESENCE = "CLPG"
    GET_FROSTY_MODE = "CLMG"
    SET_FROSTY_MODE = "CLMS"
    # Heidi = Core Temperature Module (heat + cool).
    GET_HEIDI_PRESENCE = "THPG"
    GET_HEIDI_MODE = "THMG"
    SET_HEIDI_MODE = "THMS"


class SleepNumberPresets:
    """Fuzion articulation preset values used by the SleepIQ app."""

    FLAT = "flat"
    ZERO_G = "zero_g"
    ANTI_SNORE = "snore"
    TV = "watch_tv"


@dataclass(frozen=True, slots=True)
class _CancelledReply:
    """A complete command whose unlabelled notification may still arrive."""

    client: BleakClient
    session: bytes | None
    deadline: float
    received: asyncio.Event = field(default_factory=asyncio.Event)


class SleepNumberController(BedController, SleepNumberActions):
    profile = FUZION

    """Controller for Sleep Number Climate 360 / FlexFit bases."""

    def __init__(
        self,
        coordinator: AdjustableBedCoordinator,
        *,
        side: str = VARIANT_AUTO,
    ) -> None:
        super().__init__(coordinator)
        self._link = SleepIQLink()
        self._transaction_lock = asyncio.Lock()
        self._notify_callback: Callable[[str, float], None] | None = None
        self._configured_side = self._normalize_side(side)
        self._notify_started = False
        self._session_uuid: bytes | None = None
        self._system_config: dict[str, object] = {}
        self._readback_hint_queue: asyncio.Queue[None] = asyncio.Queue()
        self._cancelled_replies: deque[_CancelledReply] = deque()
        self._underbed_light_level: str | None = None
        self._underbed_light_timer_minutes: int | None = None
        self._underbed_light_last_active_level = "high"
        # The app writes Low with every disable, so the bed keeps no automatic
        # level while the mode is off; the level to turn it on with is held here
        # for as long as this connection lasts.
        self._auto_light_level: str | None = None
        self._bed_presence_states: dict[str, str] = {}
        self._bed_presence_state: str | None = None
        self._bed_presence_channel_primed = False
        self._bed_presence_lock = asyncio.Lock()
        self._bed_presence_last_poll_monotonic: float = 0.0
        self._sleep_number_settings: dict[str, int | None] = dict.fromkeys(
            _SLEEP_NUMBER_BED_PRESENCE_QUERY_SIDES,
            None,
        )
        self._sleep_number_setting: int | None = None
        self._footwarming_states: dict[str, _FootwarmingSideState] = {
            side: _FootwarmingSideState() for side in _SLEEP_NUMBER_BED_PRESENCE_QUERY_SIDES
        }
        self._footwarming_present = False
        self._footwarming_level = "off"
        self._footwarming_timer_minutes = _SLEEP_NUMBER_DEFAULT_THERMAL_TIMER_MINUTES
        self._footwarming_remaining_time_minutes = 0
        self._footwarming_total_remaining_time_minutes = 0
        self._footwarming_last_active_level = _SLEEP_NUMBER_DEFAULT_FOOTWARMING_LEVEL
        self._frosty_states: dict[str, _FrostySideState] = {
            side: _FrostySideState() for side in _SLEEP_NUMBER_BED_PRESENCE_QUERY_SIDES
        }
        self._frosty_present = False
        self._frosty_mode = "off"
        self._frosty_timer_minutes = _SLEEP_NUMBER_DEFAULT_THERMAL_TIMER_MINUTES
        self._frosty_remaining_time_minutes = 0
        # Last active cooling preset name for Frosty resume-on.
        self._frosty_last_active_preset = "low"
        self._heidi_states: dict[str, _HeidiSideState] = {
            side: _HeidiSideState() for side in _SLEEP_NUMBER_BED_PRESENCE_QUERY_SIDES
        }
        self._heidi_present = False
        self._heidi_mode = "off"
        self._heidi_timer_minutes = _SLEEP_NUMBER_DEFAULT_THERMAL_TIMER_MINUTES
        self._heidi_remaining_time_minutes = 0
        # Heidi supports both heating and cooling; track each independently
        # so OFF → HEAT and OFF → COOL transitions can restore the most
        # recent preset that was valid for that direction.
        self._heidi_last_active_hvac = _THERMAL_HVAC_COOL
        self._heidi_last_active_heating_preset = "low"
        self._heidi_last_active_cooling_preset = "low"

    @property
    def sleep_number_command_names(self) -> tuple[str, ...]:
        """Return only the artifact-proven semantic service operations."""
        return tuple(COMMANDS)

    def validate_sleep_number_command(self, command: str, parameters: Mapping[str, object]) -> None:
        """Validate the entire command before any GATT operation."""
        format_command(command, parameters)
        requested_side = parameters.get("side")
        program = parameters.get("program")
        if isinstance(program, Mapping):
            requested_side = program.get("side")
        if (
            self.command_side is not None
            and requested_side is not None
            and requested_side != self.command_side
        ):
            raise ValueError("The side in the command does not match the targeted side. Use the same side")
        spec = COMMANDS[command]
        if self._system_config:
            if requested_side is not None and requested_side not in self._feature_sides:
                raise ValueError("This bed has no air chamber on that side")
            pressure_keys = {"SNCG", "SNFG", "SNFS", "PSNS", "PSNI", "LRAG", "LRAS", "LBPS"}
            articulation_keys = {
                "ACTG",
                "ACTS",
                "ASTM",
                "ACTM",
                "AGCP",
                "ACGP",
                "ACSP",
                "ASTP",
                "ACPS",
                "ACCP",
                "ACHA",
                "ACHG",
                "ACHS",
                "ACFR",
            }
            if spec.key in pressure_keys and not self.supports_sleep_number_setting:
                raise ValueError("Pressure control is not enabled on this bed")
            if (
                spec.key in articulation_keys
                and self._system_config["articulation_enable_flag"] != "yes"
            ):
                raise ValueError("Articulation is not enabled on this bed")
            if spec.key in {"UBLS", "UBLG", "UBAS", "UBAG"} and not self.supports_lights:
                raise ValueError("Underbed light is not enabled on this bed")
            if (
                spec.key in {"FWPG", "FWTG", "FWTS"}
                and self._system_config["rapid_sleep_setting_enable_flag"] != "yes"
            ):
                raise ValueError("Footwarming is not enabled on this bed")
            thermal = self._system_config["thermal_control_enabled_flag"]
            if spec.key in {"CLPG", "CLMG", "CLMS"} and thermal != "cool":
                raise ValueError("Cooling module is not enabled on this bed")
            if spec.key in {"THPG", "THMG", "THMS"} and thermal != "heat_cool":
                raise ValueError("Core temperature module is not enabled on this bed")
            side = str(requested_side)
            if spec.key == "FWTS":
                self._require_module("warming", side)
            elif spec.key == "CLMS":
                self._require_module("cooling", side)
            elif spec.key == "THMS":
                self._require_module("core", side)
            if (
                spec.key.startswith("TTP")
                and thermal == "none"
                and self._system_config["rapid_sleep_setting_enable_flag"] != "yes"
            ):
                raise ValueError("Temperature programs require a thermal feature")
            if isinstance(program, Mapping) or spec.key == "TTPM":
                if not (
                    self._footwarming_states[side].present
                    or self._frosty_states[side].present
                    or self._heidi_states[side].present
                ):
                    raise ValueError("No temperature module is present on the requested side")
            if isinstance(program, Mapping):
                if program["footwarming"] != "off":
                    self._require_module("warming", side)
                segments = program.get("segments")
                if isinstance(segments, list):
                    for segment in segments:
                        mode = segment["core_temperature"]
                        if segment["footwarming"] != "off":
                            self._require_module("warming", side)
                        if mode != "off":
                            self._require_module("cooling" if thermal == "cool" else "core", side)
                        if thermal == "cool" and mode not in {
                            "off",
                            "cooling_low",
                            "cooling_med",
                            "cooling_high",
                        }:
                            raise ValueError(
                                "This cooling module does not support the program's thermal mode"
                            )
                        if thermal == "none" and mode != "off":
                            raise ValueError(
                                "Footwarming-only programs cannot control core temperature"
                            )
            actuator = parameters.get("actuator")
            if (
                actuator is not None
                and self._system_config.get(f"{requested_side}_{actuator}_actuator") != "yes"
            ):
                raise ValueError("The requested actuator is not enabled")
            preset = parameters.get(
                "target_preset",
                parameters.get("target_preset_with_timer", parameters.get("articulation_preset")),
            )
            preset_field = {
                "zero_g": "zero_gravity",
                "watch_tv": "watch_tv",
                "snore": "snore",
                "flat": "flat",
                "favorite": "favorite",
                "read": "read",
            }.get(str(preset))
            if (
                preset_field is not None
                and self._system_config.get(f"{preset_field}_preset") != "yes"
            ):
                raise ValueError("The requested preset is not enabled")

    def _require_module(self, kind: str, side: str) -> None:
        states = {
            "warming": self._footwarming_states,
            "cooling": self._frosty_states,
            "core": self._heidi_states,
        }[kind]
        if self._system_config and not states[side].present:
            raise ValueError(f"The {kind} module is not present on the requested side")

    async def async_execute_sleep_number_command(
        self, command: str, parameters: Mapping[str, object]
    ) -> dict[str, object]:
        """Execute one validated semantic command under the coordinator lock."""
        with self._link.operation(self, self.profile):
            return await self._execute_command(command, parameters)

    async def _execute_command(
        self, command: str, parameters: Mapping[str, object]
    ) -> dict[str, object]:
        self.validate_sleep_number_command(command, parameters)
        spec, args = format_command(command, parameters)
        updates: list[StateUpdate] = []
        if spec.key == "SPRS":
            updates.append(PRIVACY(parameters["sleepiq_privacy_state"] == "paused"))
        elif spec.key == "LRAS":
            updates.append(
                sided(RESPONSIVE_AIR, str(parameters["side"]))(
                    parameters["responsive_air_enable_flag"] == "1"
                )
            )
        elif spec.key == "UBAS":
            updates.append(AUTO_LIGHT(args[0] == "true"))
            if args[0] == "true" and args[1] in _AUTO_LIGHT_LEVELS:
                updates.append(AUTO_LIGHT_LEVEL(args[1]))
        try:
            with self.sent_state(*updates):
                values = await self._send_bamkey_command(
                    spec.key, *args, expected_args=len(spec.response)
                )
            result = parse_response(spec, values)
            if spec.key in _MOVEMENT_COMMANDS and not self._coordinator.disable_angle_sensing:
                await self._monitor_articulation(spec.key, parameters)
        except BaseException:
            if spec.key in _MOVEMENT_COMMANDS and self._link.control_started:
                # Finish release while the command still owns the shared queue;
                # a replacement must not race the old command's global halt.
                try:
                    await settled(self.stop_all())
                except Exception as err:
                    note_release_failed(err)
                    _LOGGER.warning("Sleep Number movement cleanup failed", exc_info=True)
            raise
        if spec.key in {"ACHA", "ACCP"} and not self._coordinator.disable_angle_sensing:
            sides = self._feature_sides if spec.key == "ACHA" else (str(parameters["side"]),)
            await self._read_stopped_positions(sides)
        if command == "get_temperature_programs":
            settings = await self.async_execute_sleep_number_command(
                "get_temperature_program_settings", parameters
            )
            return {
                "programs": combine_temperature_programs(
                    result["program_json"], settings["program_json"]
                )
            }
        if spec.key in {"SPRG", "SPRS"}:
            value = result.get("sleepiq_privacy_state", parameters.get("sleepiq_privacy_state"))
            self.forward_controller_state_updates(
                PRIVACY(None if value == "unknown" else value == "paused")
            )
        elif spec.key in {"LRAG", "LRAS"}:
            value = result.get(
                "responsive_air_enable_flag", parameters.get("responsive_air_enable_flag")
            )
            self.forward_controller_state_updates(
                sided(RESPONSIVE_AIR, str(parameters["side"]))(value in {"1", "2"})
            )
        elif spec.key in {"UBAG", "UBAS"}:
            enabled = result.get(_AUTO_LIGHT_ENABLED, parameters.get(_AUTO_LIGHT_ENABLED)) == "true"
            level = result.get(_AUTO_LIGHT_INTENSITY, parameters.get(_AUTO_LIGHT_INTENSITY))
            # A level reported or written with the mode off is the app's ignored
            # Low: it only fills in for a level this controller does not hold.
            if isinstance(level, str) and level in _AUTO_LIGHT_LEVELS:
                if enabled or (spec.key == "UBAG" and self._auto_light_level is None):
                    self._auto_light_level = level
            self.forward_controller_state_updates(
                AUTO_LIGHT(enabled), AUTO_LIGHT_LEVEL(self._auto_light_level)
            )
        return result

    async def set_sleepiq_auto_light(self, enabled: bool) -> None:
        """Turn the automatic under-bed light on at its level, or off."""
        with self._link.operation(self, self.profile):
            await self._execute_command("get_underbed_light_auto_mode_status", {})
            await self._execute_command(
                "set_underbed_light_auto_mode",
                {
                    _AUTO_LIGHT_ENABLED: "true" if enabled else "false",
                    # The app turns the mode on at Low when it has no level.
                    _AUTO_LIGHT_INTENSITY: self._auto_light_level or "low",
                },
            )

    async def set_sleepiq_auto_light_level(self, level: str) -> None:
        """Set the automatic light's level without changing whether it is on."""
        with self._link.operation(self, self.profile):
            try:
                state = await self._execute_command("get_underbed_light_auto_mode_status", {})
            except ValueError as err:
                # Writing needs the on/off flag, and guessing it could switch the mode.
                raise failed("sleep_number_auto_light_not_reported") from err
            if state[_AUTO_LIGHT_ENABLED] == "true":
                await self._execute_command(
                    "set_underbed_light_auto_mode",
                    {_AUTO_LIGHT_ENABLED: "true", _AUTO_LIGHT_INTENSITY: level},
                )
                return
            # No frame carries a level with the mode off: turning it on sends it.
            self._auto_light_level = level
            self.forward_controller_state_updates(AUTO_LIGHT_LEVEL(level))

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        if not self._system_config or not self.supports_lights:
            return ()
        return (
            ControllerSelectSpec(
                "sleepiq_auto_light_level",
                "sleepiq_auto_light_level",
                AUTO_LIGHT_LEVEL,
                _AUTO_LIGHT_LEVELS,
                lambda ctrl, level: require_controller(
                    ctrl, SleepNumberController
                ).set_sleepiq_auto_light_level(level),
                card=CARD_LIGHTING,
            ),
        )

    @property
    def supports_clock_sync(self) -> bool:
        return True

    async def sync_clock(self) -> None:
        await self.async_execute_sleep_number_command(
            "set_system_time", {"date_time": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S")}
        )

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        if not self._system_config:
            return ()
        specs = [
            ControllerSwitchSpec(
                "sleepiq_privacy",
                "sleepiq_privacy",
                lambda ctrl, enabled: action(
                    "set_sleepiq_privacy_state",
                    {"sleepiq_privacy_state": "paused" if enabled else "active"},
                )(ctrl),
                PRIVACY,
                entity_category=EntityCategory.CONFIG,
            )
        ]
        if self.supports_sleep_number_setting:
            for side in self._feature_sides:
                if self.command_side is not None and side != self.command_side:
                    continue
                specs.append(
                    ControllerSwitchSpec(
                        f"sleepiq_responsive_air_{side}",
                        "sleepiq_responsive_air",
                        lambda ctrl, enabled, side=side: action(
                            "set_responsive_air_enabled_status",
                            {"side": side, "responsive_air_enable_flag": "1" if enabled else "0"},
                        )(ctrl),
                        sided(RESPONSIVE_AIR, side),
                        translation_placeholders={"side": side.capitalize()},
                    )
                )
        if self.supports_lights:
            specs.append(
                ControllerSwitchSpec(
                    "sleepiq_auto_light",
                    "sleepiq_auto_light",
                    lambda ctrl, enabled: require_controller(
                        ctrl, SleepNumberController
                    ).set_sleepiq_auto_light(enabled),
                    AUTO_LIGHT,
                    card=CARD_LIGHTING,
                )
            )
        return tuple(specs)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        if not self._system_config:
            return ()
        specs: list[ControllerButtonSpec] = []
        for key, label, command, parameters in (
            ("sleepiq_restart", "Restart bed", "reboot_system", {"reboot_device": "both"}),
            ("sleepiq_home", "Calibrate bed position", "starts_actuator_homing", {}),
            (
                "sleepiq_reset_presets",
                "Reset saved positions",
                "reset_articulation_presets",
                {"side": self._side, "preset": "all"},
            ),
        ):
            if (
                command != "reboot_system"
                and self._system_config.get("articulation_enable_flag") != "yes"
            ):
                continue
            spec = catalog_button(
                key,
                label,
                action(command, parameters),
                kind=Kind.EXTRA,
                diagnostic=True,
                requires_confirmation=True,
            )
            if spec is not None:
                specs.append(spec)
        return tuple(specs)

    @property
    def supports_preset_reading(self) -> bool:
        return self._system_config.get("read_preset") == "yes"

    async def preset_reading(self) -> None:
        await self._send_preset("read")

    @staticmethod
    def _normalize_side(side: str | None) -> str:
        """Normalize the configured side selection."""
        if side == SLEEP_NUMBER_VARIANT_RIGHT:
            return SLEEP_NUMBER_VARIANT_RIGHT
        return SLEEP_NUMBER_VARIANT_LEFT

    @property
    def _side(self) -> str:
        """Return the per-call side, falling back to the legacy configured side."""
        if self._system_config.get("chamber_type") == "single":
            return SLEEP_NUMBER_VARIANT_RIGHT
        if self.command_side in _SLEEP_NUMBER_BED_PRESENCE_QUERY_SIDES:
            return self.command_side
        return self._configured_side

    @property
    def control_characteristic_uuid(self) -> str:
        """Return the Fuzion BamKey characteristic UUID."""
        return SLEEP_NUMBER_BAMKEY_CHAR_UUID

    @property
    def _feature_sides(self) -> tuple[str, ...]:
        """A single chamber is represented by the app's right-side commands."""
        if self._system_config.get("chamber_type") == "single":
            return (SLEEP_NUMBER_VARIANT_RIGHT,)
        return _SLEEP_NUMBER_BED_PRESENCE_QUERY_SIDES

    @property
    def supports_direct_position_control(self) -> bool:
        """Sleep Number supports 0-100 target positions per actuator."""
        return True

    @property
    def supports_lights(self) -> bool:
        """Sleep Number exposes underbed light control."""
        return self._system_config.get("underbed_light_enable_flag", "yes") == "yes"

    @property
    def supports_under_bed_lights(self) -> bool:
        """Sleep Number exposes dedicated underbed light settings."""
        return self._system_config.get("underbed_light_enable_flag", "yes") == "yes"

    @property
    def supports_discrete_light_control(self) -> bool:
        """Sleep Number has explicit underbed light on/off states."""
        return self._system_config.get("underbed_light_enable_flag", "yes") == "yes"

    @property
    def supports_light_level_control(self) -> bool:
        """Sleep Number supports off/low/medium/high light levels."""
        return self._system_config.get("underbed_light_enable_flag", "yes") == "yes"

    @property
    def light_level_max(self) -> int:
        """Sleep Number exposes four discrete light levels."""
        return 3

    @property
    def supports_light_timer(self) -> bool:
        """Sleep Number exposes underbed light timers."""
        return self._system_config.get("underbed_light_enable_flag", "yes") == "yes"

    @property
    def light_timer_options(self) -> list[str]:
        """Return the SleepIQ underbed light timer options."""
        return [
            self._format_light_timer_option(minutes)
            for minutes in _SLEEP_NUMBER_LIGHT_TIMER_OPTIONS
        ]

    @property
    def light_auto_off_seconds(self) -> int | None:
        """Return the configured auto-off timeout when one is active."""
        if self._underbed_light_timer_minutes is None or self._underbed_light_timer_minutes <= 0:
            return None
        return self._underbed_light_timer_minutes * 60

    @property
    def supports_bed_presence(self) -> bool:
        """Sleep Number exposes side occupancy via LBPG."""
        return True

    @property
    def bed_presence_sides(self) -> tuple[str, ...]:
        """Return the sides exposed by Sleep Number occupancy queries."""
        return _SLEEP_NUMBER_BED_PRESENCE_QUERY_SIDES

    @property
    def supports_sleep_number_setting(self) -> bool:
        """Sleep Number exposes firmness adjustment for the configured side."""
        return self._system_config.get("pressure_control_enabled_flag", "yes") == "yes"

    @property
    def sleep_number_setting_sides(self) -> tuple[str, ...]:
        """Return the sides that expose Sleep Number firmness controls."""
        return self._feature_sides

    @property
    def sleep_number_setting_min(self) -> int:
        """Return the minimum supported Sleep Number firmness value."""
        return _SLEEP_NUMBER_SLEEP_SETTING_MIN

    @property
    def sleep_number_setting_max(self) -> int:
        """Return the maximum supported Sleep Number firmness value."""
        return _SLEEP_NUMBER_SLEEP_SETTING_MAX

    @property
    def sleep_number_setting_step(self) -> int:
        """Return the native increment used for Sleep Number firmness."""
        return _SLEEP_NUMBER_SLEEP_SETTING_STEP

    @property
    def supports_footwarming_climate(self) -> bool:
        """Return True when footwarming is present on the connected bed."""
        return any(state.present for state in self._footwarming_states.values())

    @property
    def footwarming_climate_sides(self) -> tuple[str, ...]:
        """Return the sides that expose footwarming controls."""
        return tuple(
            side
            for side in _SLEEP_NUMBER_BED_PRESENCE_QUERY_SIDES
            if self._footwarming_states[side].present
        )

    @property
    def supports_thermal_climate(self) -> bool:
        """Return True when either Frosty or Heidi is present on the bed."""
        return any(
            self._frosty_states[side].present or self._heidi_states[side].present
            for side in _SLEEP_NUMBER_BED_PRESENCE_QUERY_SIDES
        )

    @property
    def thermal_climate_sides(self) -> tuple[str, ...]:
        """Return the sides that expose thermal controls."""
        return tuple(
            side
            for side in _SLEEP_NUMBER_BED_PRESENCE_QUERY_SIDES
            if self._frosty_states[side].present or self._heidi_states[side].present
        )

    @property
    def thermal_supports_heating(self) -> bool:
        """Return True when the active thermal backend can heat.

        Only Heidi (Core Temperature Module) supports heating; Frosty is
        cooling-only.
        """
        return self._heidi_states[self._side].present

    @property
    def footwarming_timer_options(self) -> list[str]:
        """Return available footwarming timer options (30m – 6h)."""
        if not self.supports_footwarming_climate:
            return []
        return [
            self._format_thermal_timer_option(minutes)
            for minutes in _SLEEP_NUMBER_FOOTWARMING_TIMER_OPTIONS
        ]

    @property
    def thermal_timer_options(self) -> list[str]:
        """Return available cooling/heating timer options (30m – 10h)."""
        if not self.supports_thermal_climate:
            return []
        return [
            self._format_thermal_timer_option(minutes)
            for minutes in _SLEEP_NUMBER_THERMAL_TIMER_OPTIONS
        ]

    @property
    def requires_notification_channel(self) -> bool:
        """Command acks and query responses arrive as notifications."""
        return True

    @property
    def allow_position_polling_during_commands(self) -> bool:
        """Sleep Number bamkey commands must own the response queue exclusively."""
        return False

    @property
    def supports_preset_flat(self) -> bool:
        return self._system_config.get("flat_preset", "yes") == "yes"

    @property
    def supports_preset_zero_g(self) -> bool:
        return self._system_config.get("zero_gravity_preset", "yes") == "yes"

    @property
    def supports_preset_anti_snore(self) -> bool:
        return self._system_config.get("snore_preset", "yes") == "yes"

    @property
    def supports_preset_tv(self) -> bool:
        return self._system_config.get("watch_tv_preset", "yes") == "yes"

    @property
    def position_number_specs(self) -> tuple[PositionNumberSpec, ...]:
        """Expose back/legs as percentage sliders; the foundation reports percent."""
        return tuple(
            build_position_number_spec(motor, max_value=100.0, unit=POSITION_UNIT_PERCENT)
            for motor, actuator in (("back", "head"), ("legs", "foot"))
            if self._actuator_enabled(actuator)
        )

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        """Expose the selected side as a two-axis bed."""
        specs = (
            MotorControlSpec(
                key="back",
                translation_key="back",
                open_fn=lambda ctrl: ctrl.move_back_up(),
                close_fn=lambda ctrl: ctrl.move_back_down(),
                stop_fn=lambda ctrl: ctrl.move_back_stop(),
                max_angle=100,
            ),
            MotorControlSpec(
                key="legs",
                translation_key="legs",
                open_fn=lambda ctrl: ctrl.move_legs_up(),
                close_fn=lambda ctrl: ctrl.move_legs_down(),
                stop_fn=lambda ctrl: ctrl.move_legs_stop(),
                max_angle=100,
            ),
        )
        return tuple(
            spec for spec in specs if self._actuator_enabled(self._motor_to_actuator(spec.key))
        )

    def _actuator_enabled(self, actuator: str, side: str | None = None) -> bool:
        return (
            self._system_config.get("articulation_enable_flag", "yes") == "yes"
            and self._system_config.get(f"{side or self._side}_{actuator}_actuator", "yes") == "yes"
        )

    def angle_to_native_position(self, motor: str, angle: float) -> int:
        """Convert direct-position values to Sleep Number's 0-100 native range."""
        return max(_SLEEP_NUMBER_MIN_POSITION, min(_SLEEP_NUMBER_MAX_POSITION, round(angle)))

    @staticmethod
    def _require_side(side: str) -> str:
        """Validate and normalize an explicit left/right side value."""
        normalized = side.strip().lower()
        if normalized not in _SLEEP_NUMBER_BED_PRESENCE_QUERY_SIDES:
            raise ValueError(f"Unsupported Sleep Number side: {side}")
        return normalized

    def get_footwarming_state_for_side(self, side: str) -> dict[str, Any]:
        """Return the cached footwarming state for a specific side."""
        normalized_side = self._require_side(side)
        state = self._footwarming_states[normalized_side]
        return {
            "side": normalized_side,
            "present": state.present,
            "hvac_mode": "heat" if state.level != "off" else "off",
            "preset_mode": None if state.level == "off" else state.level,
            "timer_option": self._format_thermal_timer_option(state.timer_minutes),
            "remaining_time_minutes": state.remaining_minutes,
            "total_remaining_time_minutes": state.total_remaining_minutes,
            "level": state.level,
        }

    def get_frosty_state_for_side(self, side: str) -> dict[str, Any]:
        """Return the cached Frosty state for a specific side."""
        normalized_side = self._require_side(side)
        state = self._frosty_states[normalized_side]
        return {
            "side": normalized_side,
            "present": state.present,
            "hvac_mode": _THERMAL_HVAC_COOL if state.mode != "off" else _THERMAL_HVAC_OFF,
            "preset_mode": _FROSTY_MODE_TO_COOLING_PRESET.get(state.mode),
            "timer_option": self._format_thermal_timer_option(state.timer_minutes),
            "remaining_time_minutes": state.remaining_minutes,
            "mode": state.mode,
        }

    def get_heidi_state_for_side(self, side: str) -> dict[str, Any]:
        """Return the cached Heidi state for a specific side."""
        normalized_side = self._require_side(side)
        state = self._heidi_states[normalized_side]
        hvac_mode, preset = self._heidi_hvac_and_preset(state.mode)
        return {
            "side": normalized_side,
            "present": state.present,
            "hvac_mode": hvac_mode,
            "preset_mode": preset,
            "timer_option": self._format_thermal_timer_option(state.timer_minutes),
            "remaining_time_minutes": state.remaining_minutes,
            "mode": state.mode,
        }

    def get_thermal_state_for_side(self, side: str) -> dict[str, Any]:
        """Return the cached unified thermal state for a specific side."""
        normalized_side = self._require_side(side)
        backend = self._thermal_backend_for_side(normalized_side)
        if backend == _THERMAL_BACKEND_HEIDI:
            state = self.get_heidi_state_for_side(normalized_side)
        elif backend == _THERMAL_BACKEND_FROSTY:
            state = self.get_frosty_state_for_side(normalized_side)
        else:
            return {
                "side": normalized_side,
                "backend": None,
                "present": False,
                "hvac_mode": _THERMAL_HVAC_OFF,
                "preset_mode": None,
                "supports_heating": False,
                "timer_option": self._format_thermal_timer_option(
                    _SLEEP_NUMBER_DEFAULT_THERMAL_TIMER_MINUTES
                ),
                "remaining_time_minutes": 0,
                "mode": "off",
            }
        state["backend"] = backend
        state["supports_heating"] = backend == _THERMAL_BACKEND_HEIDI
        return state

    def _thermal_backend_for_side(self, side: str) -> str | None:
        """Return which thermal module backs the unified climate entity for a side."""
        normalized_side = self._require_side(side)
        if self._heidi_states[normalized_side].present:
            return _THERMAL_BACKEND_HEIDI
        if self._frosty_states[normalized_side].present:
            return _THERMAL_BACKEND_FROSTY
        return None

    @staticmethod
    def _heidi_hvac_and_preset(raw_mode: str) -> tuple[str, str | None]:
        """Map a raw Heidi ThermalMode value to (hvac_mode, preset_name)."""
        if raw_mode in _HEIDI_HEATING_MODES:
            return _THERMAL_HVAC_HEAT, _HEIDI_MODE_TO_HEATING_PRESET.get(raw_mode)
        if raw_mode in _HEIDI_COOLING_MODES:
            return _THERMAL_HVAC_COOL, _HEIDI_MODE_TO_COOLING_PRESET.get(raw_mode)
        return _THERMAL_HVAC_OFF, None

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        """Subscribe to bamkey notifications used for responses."""
        self._notify_callback = callback

        if self._notify_started:
            return

        client = self.client
        if client is None or not client.is_connected:
            raise ConnectionError("Not connected to bed")
        link = self._link.capture(self, self.profile)

        self._drain_readback_hint_queue()
        async with self.ble_lock:
            self._link.check(self, self.profile, link)
            self._session_uuid = await async_read_sleep_number_session(client)
        self._link.check(self, self.profile, link)
        await client.start_notify(
            SLEEP_NUMBER_BAMKEY_CHAR_UUID,
            lambda sender, data: (
                self._handle_bamkey_notification(sender, data)
                if self._link.generation is link.generation and self.client is link.client
                else None
            ),
        )
        self._link.check(self, self.profile, link)
        self._notify_started = True

    async def stop_notify(self) -> None:
        """End local ownership before awaiting unsubscribe on the original client."""
        link = self._link.clear()
        was_started = self._notify_started
        self._notify_callback = None
        self._notify_started = False
        self._session_uuid = None
        if link is not None and not link.client.is_connected:
            while self._cancelled_replies:
                self._cancelled_replies.popleft().received.set()
        self._bed_presence_channel_primed = False
        self._drain_readback_hint_queue()
        self._clear_switch_state()
        if (
            link is None
            or not link.client.is_connected
            or not was_started
            or not self._link.owns(self)
        ):
            return
        try:
            await link.client.stop_notify(SLEEP_NUMBER_BAMKEY_CHAR_UUID)
        except BleakError:
            _LOGGER.debug("Failed to stop Sleep Number notifications", exc_info=True)

    async def read_positions(self, motor_count: int = 2) -> None:
        """Read actuator positions, preserving explicit logical-side ownership."""
        await self._read_positions_for_side(self._side)

    async def _read_positions_for_side(
        self, side: str, *, cancel_event: asyncio.Event | None = None
    ) -> dict[str, int]:
        """Publish measured positions without attributing another side to this view."""
        positions: dict[str, int] = {}
        logical_side = self.command_side if side == self._side else side
        for motor, actuator in (("back", "head"), ("legs", "foot")):
            if not self._actuator_enabled(actuator, side):
                continue
            position = await self._read_actuator_position(
                actuator, side=side, cancel_event=cancel_event
            )
            positions[actuator] = position
            if self._notify_callback is not None:
                key = f"{logical_side}_{motor}" if logical_side else motor
                self._notify_callback(key, float(position))
        return positions

    async def read_non_notifying_positions(self) -> None:
        """Sleep Number uses request/response reads rather than streaming positions."""
        await self.read_positions()

    async def set_motor_position(self, motor: str, position: int) -> None:
        """Set a motor target position on the selected side."""
        actuator = self._motor_to_actuator(motor)
        normalized = max(_SLEEP_NUMBER_MIN_POSITION, min(_SLEEP_NUMBER_MAX_POSITION, int(position)))
        await self.async_execute_sleep_number_command(
            "set_actuator_target_position",
            {
                "side": self._side,
                "actuator": actuator,
                "target_actuator_position": normalized,
            },
        )

    async def _send_stop_for_motor(self, motor: str) -> None:
        """Use the app's global foundation halt, including on user release."""
        await self.stop_all()

    async def move_head_up(self) -> None:
        await self.move_back_up()

    async def move_head_down(self) -> None:
        await self.move_back_down()

    async def move_head_stop(self) -> None:
        await self.move_back_stop()

    async def move_back_up(self) -> None:
        await self.set_motor_position("back", _SLEEP_NUMBER_MAX_POSITION)

    async def move_back_down(self) -> None:
        await self.set_motor_position("back", _SLEEP_NUMBER_MIN_POSITION)

    async def move_back_stop(self) -> None:
        await self._send_stop_for_motor("back")

    async def move_legs_up(self) -> None:
        await self.set_motor_position("legs", _SLEEP_NUMBER_MAX_POSITION)

    async def move_legs_down(self) -> None:
        await self.set_motor_position("legs", _SLEEP_NUMBER_MIN_POSITION)

    async def move_legs_stop(self) -> None:
        await self._send_stop_for_motor("legs")

    async def move_feet_up(self) -> None:
        await self.move_legs_up()

    async def move_feet_down(self) -> None:
        await self.move_legs_down()

    async def move_feet_stop(self) -> None:
        await self.move_legs_stop()

    async def stop_all(self) -> None:
        try:
            await self._send_bamkey_command("ACHA", cancel_event=asyncio.Event())
        except ReplyTimeout:
            # A lone ACK after cancellation cannot confirm the halt. Still try
            # to measure both sides after the response deadline has passed.
            if not self._coordinator.disable_angle_sensing:
                await self._read_stopped_positions(self._feature_sides)
            raise
        if not self._coordinator.disable_angle_sensing:
            await self._read_stopped_positions(self._feature_sides)

    async def lights_on(self) -> None:
        """Turn on the underbed light using the last active or default level."""
        target_level = self._underbed_light_last_active_level
        if target_level == "off":
            target_level = "high"
        await self._apply_underbed_light_settings(level=target_level)

    async def lights_off(self) -> None:
        """Turn off the underbed light while preserving the timer selection."""
        await self._apply_underbed_light_settings(level="off")

    async def set_light_level(self, level: int) -> None:
        """Set the Sleep Number underbed light level."""
        normalized = max(0, min(self.light_level_max, int(level)))
        await self._apply_underbed_light_settings(
            level=_SLEEP_NUMBER_LIGHT_VALUE_TO_LEVEL[normalized]
        )

    async def set_light_timer(self, timer_option: str) -> None:
        """Set the Sleep Number underbed light auto-off timer."""
        await self._apply_underbed_light_settings(
            timer_minutes=self._parse_light_timer_option(timer_option)
        )

    async def read_bed_presence(self) -> bool | None:
        """Read occupancy state for the configured bed side.

        Always sends a fresh BAMG query. Callers that need to deduplicate
        rapid polls across multiple binary-sensor entities should use
        ``read_bed_presence_cached`` instead, which applies a TTL cache on
        top of this method.
        """
        states = await self._read_bed_presence_states()
        self._bed_presence_last_poll_monotonic = asyncio.get_running_loop().time()
        return self._presence_state_to_bool(states[self._side])

    async def read_bed_presence_cached(self) -> bool | None:
        """Read bed presence with a short TTL cache for entity polling.

        The unified thermal/occupancy data path means one BAMG query already
        refreshes both ``bed_presence_left`` and ``bed_presence_right``. When
        both per-side sensors are enabled in Home Assistant they poll
        independently on their own update cycles, so this method deduplicates
        follow-up polls that arrive within the TTL window.
        """
        async with self._bed_presence_lock:
            now = asyncio.get_running_loop().time()
            if (
                self._bed_presence_states
                and now - self._bed_presence_last_poll_monotonic < _BED_PRESENCE_POLL_TTL_SECONDS
            ):
                cached = self._bed_presence_states.get(self._side)
                if cached is not None:
                    return self._presence_state_to_bool(cached)
            return await self.read_bed_presence()

    async def async_on_connect(self, session: ControllerSession) -> None:
        """Subscribe, then record the bond the Auth session check just proved."""
        self._link.session = session
        client = self.client
        if client is None:
            raise ConnectionError("Not connected to bed")
        for uuid, required in (
            (SLEEP_NUMBER_AUTH_CHAR_UUID, {"read"}),
            (SLEEP_NUMBER_TRANSFER_INFO_CHAR_UUID, {"read"}),
            (SLEEP_NUMBER_BULK_CHAR_UUID, {"read", "write-without-response", "notify"}),
            (SLEEP_NUMBER_BAMKEY_CHAR_UUID, {"read", "write-without-response", "notify"}),
        ):
            characteristic = client.services.get_characteristic(uuid)
            if characteristic is None or not required.issubset(characteristic.properties):
                raise BleakError("Sleep Number required GATT role or properties missing")
        # Notification startup first validates the Auth session. Reuse that
        # proof instead of reading Auth again after subscriptions exist.
        await session.async_start_notify()
        await session.async_record_verified_bond()

    async def async_after_connect(self, session: ControllerSession) -> None:
        await self.query_config()

    async def query_config(self) -> None:
        with self._link.operation(self, self.profile):
            await self._query_config_on_link()

    async def _query_config_on_link(self) -> None:
        """Load Sleep Number feature state needed for entity creation.

        Only protocol-level failures (``ValueError``: bad payload, unsupported
        bamkey, etc.) are swallowed here. Transport failures (``BleakError``,
        ``ConnectionError``, ``TimeoutError``) are allowed to propagate so a
        single flaky BLE read does not silently suppress the corresponding
        entities for the rest of the setup; the caller will retry the
        connection on its next cycle.
        """
        await self._ensure_notifications_started()
        self._system_config = await self.async_execute_sleep_number_command(
            "get_system_configuration", {}
        )
        self.forward_controller_state_updates(CONFIGURATION(self._system_config))
        if self.supports_sleep_number_setting:
            for side in self._feature_sides:
                with contextlib.suppress(ValueError):
                    await self.read_sleep_number_setting_for_side(side)
        for side in _SLEEP_NUMBER_BED_PRESENCE_QUERY_SIDES:
            if side not in self._feature_sides:
                self._store_footwarming_present_for_side(side, False)
                self._store_frosty_present_for_side(side, False)
                self._store_heidi_present_for_side(side, False)
        for side in self._feature_sides:
            footwarming = self._system_config["rapid_sleep_setting_enable_flag"] == "yes"
            thermal = self._system_config["thermal_control_enabled_flag"]
            warming_present = cooling_present = core_present = False
            if footwarming:
                with contextlib.suppress(ValueError):
                    present = await self.async_execute_sleep_number_command(
                        "get_footwarming_presence", {"side": side}
                    )
                    warming_present = present["footwarming_presence_flag"] == 1
            if thermal == "cool":
                with contextlib.suppress(ValueError):
                    present = await self.async_execute_sleep_number_command(
                        "get_frosty_presence", {"side": side}
                    )
                    cooling_present = present["frosty_presence"] == "true"
            elif thermal == "heat_cool":
                with contextlib.suppress(ValueError):
                    present = await self.async_execute_sleep_number_command(
                        "get_heidi_presence", {"side": side}
                    )
                    core_present = present["heidi_presence"] == "true"
            self._store_footwarming_present_for_side(side, warming_present)
            self._store_frosty_present_for_side(side, cooling_present)
            self._store_heidi_present_for_side(side, core_present)
            if warming_present:
                with contextlib.suppress(ValueError):
                    await self.read_footwarming_state_for_side(side)
            if cooling_present:
                with contextlib.suppress(ValueError):
                    await self.read_frosty_state_for_side(side)
            elif core_present:
                with contextlib.suppress(ValueError):
                    await self.read_heidi_state_for_side(side)
        await self._hydrate_switches()

    def _clear_switch_state(self) -> None:
        if not self._link.owns(self):
            return
        self.forward_controller_state_updates(
            PRIVACY(None),
            AUTO_LIGHT(None),
            AUTO_LIGHT_LEVEL(None),
            *(sided(RESPONSIVE_AIR, side)(None) for side in _SLEEP_NUMBER_BED_PRESENCE_QUERY_SIDES),
        )

    async def _hydrate_switches(self) -> None:
        self._clear_switch_state()
        queries: list[tuple[str, dict[str, object]]] = [("get_sleepiq_privacy_state", {})]
        if self.supports_sleep_number_setting:
            queries.extend(
                ("get_responsive_air_enabled_status", {"side": side})
                for side in self._feature_sides
            )
        if self.supports_lights:
            queries.append(("get_underbed_light_auto_mode_status", {}))
        for command, parameters in queries:
            # Optional settings do not make older firmware unusable when it
            # cannot answer. A broken link still propagates to connection recovery.
            with contextlib.suppress(ValueError, ReplyTimeout):
                await self.async_execute_sleep_number_command(command, parameters)

    def forward_controller_state_updates(self, *updates: StateUpdate) -> None:
        if self._link.permits_state(self, self.profile):
            super().forward_controller_state_updates(*updates)

    async def read_sleep_number_setting_for_side(self, side: str) -> int:
        """Read a specific side's Sleep Number setting."""
        normalized_side = self._require_side(side)
        state = await self.async_execute_sleep_number_command(
            "get_sleep_number_controls", {"side": normalized_side}
        )
        value = self._normalize_sleep_number_setting(int(cast("int", state["user_sleep_number"])))
        self.forward_controller_state_updates(
            sided(ADJUSTING, normalized_side)(state["sleep_number_adjustment_status"] == "1"),
            sided(AMBIENT, normalized_side)(state["ambient_sleep_number"]),
        )
        self._store_sleep_number_setting_for_side(normalized_side, value)
        return value

    async def set_sleep_number_setting(self, value: int) -> None:
        """Start a Sleep Number firmness adjustment on the configured side.

        Wire-level this is ``PSNS <side> <target>`` which the SleepIQ app calls
        "Start Sleep Number Adjustment" — the bed then pumps air asynchronously
        toward the target. We optimistically publish the target immediately; a
        SNCG reports adjustment status; PSNI interrupts the adjustment.
        """
        await self.set_sleep_number_setting_for_side(self._side, value)

    async def set_sleep_number_setting_for_side(self, side: str, value: int) -> None:
        """Start a Sleep Number firmness adjustment on an explicit side."""
        normalized_side = self._require_side(side)
        normalized = self._normalize_sleep_number_setting(value)
        await self._send_bamkey_command(
            SleepNumberCommands.START_SLEEP_NUMBER_ADJUSTMENT,
            normalized_side,
            str(normalized),
        )
        self._store_sleep_number_setting_for_side(normalized_side, normalized)

    async def read_footwarming_state_for_side(self, side: str) -> dict[str, Any]:
        """Read and publish current footwarming settings for one side.

        ``FWTG`` returns ``<level> <remaining> <total>`` where ``total`` is
        the user-selected duration the current run was started with. It seeds
        the cached timer selection on reconnect, so the select entity reflects
        the real runtime choice rather than the default, and later
        ``turn_footwarming_on`` / preset writes resume the correct duration.
        """
        normalized_side = self._require_side(side)
        response = await self._send_bamkey_command(
            SleepNumberCommands.GET_FOOTWARMING_SETTINGS,
            normalized_side,
            expected_args=3,
        )
        level = self._normalize_footwarming_level(response[0])
        remaining = max(0, int(response[1]))
        total = max(0, int(response[2]))
        # Only seed the selection from `total` when the bed is actually
        # running a user-selected duration; zero means "not running" and we
        # want to keep whatever the user had last picked in the UI.
        seeded_timer = total if level != "off" and total > 0 else None
        self._store_footwarming_state_for_side(
            normalized_side, level, remaining, total, selected_timer_minutes=seeded_timer
        )
        return self.get_footwarming_state_for_side(normalized_side)

    async def _send_footwarming_settings_for_side(
        self, side: str, level: str, *, timer_minutes: int
    ) -> None:
        """Send FWTS with a validated level and explicit timer for one side.

        This is the single write path for footwarming state. It commits the
        cached selection only after the BLE write succeeds, so a failed write
        cannot leave the cached timer or last active level ahead of the bed.
        """
        normalized_side = self._require_side(side)
        self._require_module("warming", normalized_side)
        normalized = self._normalize_footwarming_level(level)
        await self._send_bamkey_command(
            SleepNumberCommands.SET_FOOTWARMING_SETTINGS,
            normalized_side,
            normalized,
            str(timer_minutes),
        )
        remaining = timer_minutes if normalized != "off" else 0
        total = timer_minutes if normalized != "off" else 0
        # Only commit the timer selection when we actually ran a non-off
        # duration — matching _send_heidi_mode / _send_frosty_mode.
        self._store_footwarming_state_for_side(
            normalized_side,
            normalized,
            remaining,
            total,
            selected_timer_minutes=timer_minutes if normalized != "off" else None,
        )

    async def set_footwarming_preset(self, preset: str) -> None:
        """Set the footwarming level for the configured side.

        For "off", the SleepIQ app's FuzionFootwarmingCapability preserves
        the current remaining timer rather than sending 0, so we match that
        here.
        """
        await self.set_footwarming_preset_for_side(self._side, preset)

    async def set_footwarming_preset_for_side(self, side: str, preset: str) -> None:
        """Set the footwarming level for an explicit side."""
        normalized_side = self._require_side(side)
        await self._send_footwarming_settings_for_side(
            normalized_side,
            preset,
            timer_minutes=self._footwarming_states[normalized_side].timer_minutes,
        )

    async def turn_footwarming_on(self) -> None:
        """Turn footwarming on using the last active or default preset."""
        await self.turn_footwarming_on_for_side(self._side)

    async def turn_footwarming_on_for_side(self, side: str) -> None:
        """Turn footwarming on using the last active or default preset for one side."""
        normalized_side = self._require_side(side)
        await self.set_footwarming_preset_for_side(
            normalized_side,
            self._footwarming_states[normalized_side].last_active_level,
        )

    async def turn_footwarming_off(self) -> None:
        """Turn footwarming off while preserving the selected timer."""
        await self.turn_footwarming_off_for_side(self._side)

    async def turn_footwarming_off_for_side(self, side: str) -> None:
        """Turn footwarming off while preserving the selected timer for one side."""
        await self.set_footwarming_preset_for_side(side, "off")

    async def set_footwarming_timer(self, timer_option: str) -> None:
        """Update the footwarming timer.

        When footwarming is currently off we commit locally (no BLE write
        can fail); when it's running we defer the commit until the re-send
        succeeds so the cached selection never drifts ahead of the bed.
        """
        await self.set_footwarming_timer_for_side(self._side, timer_option)

    async def set_footwarming_timer_for_side(self, side: str, timer_option: str) -> None:
        """Update the footwarming timer for one side."""
        normalized_side = self._require_side(side)
        timer_minutes = self._parse_footwarming_timer_option(timer_option)
        state = self._footwarming_states[normalized_side]
        if state.level == "off":
            state.timer_minutes = timer_minutes
            self._publish_footwarming_state_for_side(normalized_side)
            return
        await self._send_footwarming_settings_for_side(
            normalized_side,
            state.level,
            timer_minutes=timer_minutes,
        )

    async def read_frosty_state_for_side(self, side: str) -> dict[str, Any]:
        """Read and publish current Frosty settings for one side."""
        normalized_side = self._require_side(side)
        response = await self._send_bamkey_command(
            SleepNumberCommands.GET_FROSTY_MODE,
            normalized_side,
            expected_args=2,
        )
        mode = self._normalize_frosty_mode(response[0])
        remaining = max(0, int(response[1]))
        self._store_frosty_state_for_side(normalized_side, mode, remaining)
        return self.get_frosty_state_for_side(normalized_side)

    async def _send_frosty_mode(self, raw_mode: str, *, timer_minutes: int) -> None:
        """Send the CLMS command with a validated ThermalMode value."""
        await self._send_frosty_mode_for_side(self._side, raw_mode, timer_minutes=timer_minutes)

    async def _send_frosty_mode_for_side(
        self, side: str, raw_mode: str, *, timer_minutes: int
    ) -> None:
        """Send the CLMS command with a validated ThermalMode value for one side."""
        normalized_side = self._require_side(side)
        self._require_module("cooling", normalized_side)
        normalized = self._normalize_frosty_mode(raw_mode)
        await self._send_bamkey_command(
            SleepNumberCommands.SET_FROSTY_MODE,
            normalized_side,
            normalized,
            str(timer_minutes),
        )
        # The SleepIQ app sends timer=0 with OFF, so remaining is 0 when we
        # observe OFF below.
        remaining = timer_minutes if normalized != "off" else 0
        self._store_frosty_state_for_side(
            normalized_side,
            normalized,
            remaining,
            selected_timer_minutes=timer_minutes if normalized != "off" else None,
        )

    async def read_heidi_state_for_side(self, side: str) -> dict[str, Any]:
        """Read and publish current Heidi settings for one side."""
        normalized_side = self._require_side(side)
        response = await self._send_bamkey_command(
            SleepNumberCommands.GET_HEIDI_MODE,
            normalized_side,
            expected_args=2,
        )
        mode = self._normalize_heidi_mode(response[0])
        remaining = max(0, int(response[1]))
        self._store_heidi_state_for_side(normalized_side, mode, remaining)
        return self.get_heidi_state_for_side(normalized_side)

    async def _send_heidi_mode(self, raw_mode: str, *, timer_minutes: int) -> None:
        """Send the THMS command with a validated ThermalMode value."""
        await self._send_heidi_mode_for_side(self._side, raw_mode, timer_minutes=timer_minutes)

    async def _send_heidi_mode_for_side(
        self, side: str, raw_mode: str, *, timer_minutes: int
    ) -> None:
        """Send the THMS command with a validated ThermalMode value for one side."""
        normalized_side = self._require_side(side)
        self._require_module("core", normalized_side)
        normalized = self._normalize_heidi_mode(raw_mode)
        await self._send_bamkey_command(
            SleepNumberCommands.SET_HEIDI_MODE,
            normalized_side,
            normalized,
            str(timer_minutes),
        )
        remaining = timer_minutes if normalized != "off" else 0
        self._store_heidi_state_for_side(
            normalized_side,
            normalized,
            remaining,
            selected_timer_minutes=timer_minutes if normalized != "off" else None,
        )

    async def read_thermal_state_for_side(self, side: str) -> dict[str, Any]:
        """Read state from the active thermal backend for one side."""
        normalized_side = self._require_side(side)
        backend = self._thermal_backend_for_side(normalized_side)
        if backend == _THERMAL_BACKEND_HEIDI:
            await self.read_heidi_state_for_side(normalized_side)
        elif backend == _THERMAL_BACKEND_FROSTY:
            await self.read_frosty_state_for_side(normalized_side)
        return self.get_thermal_state_for_side(normalized_side)

    def get_thermal_resume_preset_for_side(self, side: str, hvac_mode: str) -> str:
        """Return the preset to resume when moving from OFF for one side.

        Heidi tracks heating and cooling presets independently, so
        ``OFF -> HEAT`` restores the last heating choice and ``OFF -> COOL``
        the last cooling choice. Frosty only has a cooling cache.
        """
        normalized_side = self._require_side(side)
        normalized = hvac_mode.strip().lower()
        backend = self._thermal_backend_for_side(normalized_side)
        if backend == _THERMAL_BACKEND_HEIDI:
            state = self._heidi_states[normalized_side]
            if normalized == _THERMAL_HVAC_HEAT:
                return state.last_active_heating_preset
            return state.last_active_cooling_preset
        return self._frosty_states[normalized_side].last_active_preset

    async def set_thermal_preset(self, preset: str, hvac_mode: str | None = None) -> None:
        """Set the unified thermal climate preset for the active backend.

        The preset must be one of low/medium/high (or boost for Heidi cooling).
        ``hvac_mode`` selects heat vs cool on Heidi beds; it is ignored on
        Frosty beds (which can only cool). Pass preset "off" to turn off.

        Cache hygiene: this method does NOT mutate ``_heidi_last_active_*``
        or ``_frosty_last_active_preset`` directly. The per-direction
        caches are only committed after ``_store_heidi_state`` /
        ``_store_frosty_state`` confirm the BLE write succeeded, so a
        failed write cannot leave the resume cache ahead of the bed.
        """
        await self.set_thermal_preset_for_side(self._side, preset, hvac_mode=hvac_mode)

    async def set_thermal_preset_for_side(
        self,
        side: str,
        preset: str,
        hvac_mode: str | None = None,
    ) -> None:
        """Set the unified thermal climate preset for an explicit side."""
        normalized_side = self._require_side(side)
        backend = self._thermal_backend_for_side(normalized_side)
        if backend is None:
            raise ValueError("No thermal module present on this Sleep Number bed")

        normalized_preset = preset.strip().lower()
        if normalized_preset == "off":
            # Per the SleepIQ app's FuzionCoolingCapability/
            # FuzionCoreTemperatureCapability, the cooling and core-temperature
            # modules are turned off with timer=0.
            if backend == _THERMAL_BACKEND_HEIDI:
                await self._send_heidi_mode_for_side(normalized_side, "off", timer_minutes=0)
            else:
                await self._send_frosty_mode_for_side(normalized_side, "off", timer_minutes=0)
            return

        if backend == _THERMAL_BACKEND_HEIDI:
            side_state = self._heidi_states[normalized_side]
            # ``boost`` is Heidi's SPECIAL_HIGH_COOLING mode and is cooling-
            # only. Always force cool regardless of the caller's hint or the
            # last-active hvac — otherwise calling
            # ``set_thermal_preset("boost")`` from OFF after Heidi last ran
            # in heat mode would raise instead of starting cooling.
            if normalized_preset == "boost":
                target_hvac = _THERMAL_HVAC_COOL
            else:
                target_hvac = (hvac_mode or side_state.last_active_hvac).strip().lower()
            if target_hvac == _THERMAL_HVAC_HEAT:
                if normalized_preset not in _HEIDI_HEATING_PRESET_TO_MODE:
                    raise ValueError(f"Unsupported Sleep Number heating preset: {preset}")
                raw_mode = _HEIDI_HEATING_PRESET_TO_MODE[normalized_preset]
            elif target_hvac == _THERMAL_HVAC_COOL:
                if normalized_preset not in _HEIDI_COOLING_PRESET_TO_MODE:
                    raise ValueError(f"Unsupported Sleep Number cooling preset: {preset}")
                raw_mode = _HEIDI_COOLING_PRESET_TO_MODE[normalized_preset]
            else:
                raise ValueError(f"Unsupported Sleep Number thermal hvac mode: {hvac_mode}")
            await self._send_heidi_mode_for_side(
                normalized_side,
                raw_mode,
                timer_minutes=side_state.timer_minutes,
            )
            return

        # Frosty (cooling-only)
        if hvac_mode is not None and hvac_mode.strip().lower() == _THERMAL_HVAC_HEAT:
            raise ValueError("Frosty (cooling module) cannot heat; only Heidi supports heating")
        if normalized_preset not in _FROSTY_COOLING_PRESET_TO_MODE:
            raise ValueError(f"Unsupported Sleep Number frosty preset: {preset}")
        await self._send_frosty_mode_for_side(
            normalized_side,
            _FROSTY_COOLING_PRESET_TO_MODE[normalized_preset],
            timer_minutes=self._frosty_states[normalized_side].timer_minutes,
        )

    async def turn_thermal_on(self) -> None:
        """Turn the unified thermal climate on using the last active preset."""
        await self.turn_thermal_on_for_side(self._side)

    async def turn_thermal_on_for_side(self, side: str) -> None:
        """Turn the unified thermal climate on using the last active preset for one side."""
        normalized_side = self._require_side(side)
        backend = self._thermal_backend_for_side(normalized_side)
        if backend is None:
            raise ValueError("No thermal module present on this Sleep Number bed")
        if backend == _THERMAL_BACKEND_HEIDI:
            hvac = self._heidi_states[normalized_side].last_active_hvac
            await self.set_thermal_preset_for_side(
                normalized_side,
                self.get_thermal_resume_preset_for_side(normalized_side, hvac),
                hvac_mode=hvac,
            )
            return
        await self.set_thermal_preset_for_side(
            normalized_side,
            self.get_thermal_resume_preset_for_side(normalized_side, _THERMAL_HVAC_COOL),
        )

    async def turn_thermal_off(self) -> None:
        """Turn the unified thermal climate off (sends timer=0)."""
        await self.turn_thermal_off_for_side(self._side)

    async def turn_thermal_off_for_side(self, side: str) -> None:
        """Turn the unified thermal climate off for one side."""
        normalized_side = self._require_side(side)
        backend = self._thermal_backend_for_side(normalized_side)
        if backend is None:
            return
        await self.set_thermal_preset_for_side(normalized_side, "off")

    async def set_thermal_timer(self, timer_option: str) -> None:
        """Update the cooling/heating timer on the active backend.

        If the backend is currently running, the new timer is re-applied via
        SET to restart the countdown. The cached timer selection is only
        committed after the BLE write succeeds (via ``_store_*_state``) so
        a failed write cannot leave the resume cache ahead of the bed.
        """
        await self.set_thermal_timer_for_side(self._side, timer_option)

    async def set_thermal_timer_for_side(self, side: str, timer_option: str) -> None:
        """Update the cooling/heating timer on the active backend for one side."""
        normalized_side = self._require_side(side)
        backend = self._thermal_backend_for_side(normalized_side)
        if backend is None:
            return
        timer_minutes = self._parse_thermal_timer_option(timer_option)
        if backend == _THERMAL_BACKEND_HEIDI:
            state = self._heidi_states[normalized_side]
            if state.mode == "off":
                # Nothing currently running: safe to commit locally and
                # publish — no BLE write can fail.
                state.timer_minutes = timer_minutes
                self._publish_heidi_state_for_side(normalized_side)
                self._publish_thermal_state_for_side(normalized_side)
                return
            # Re-send the current mode with the new timer; _store_heidi_state
            # (via _send_heidi_mode) commits _heidi_timer_minutes on success.
            await self._send_heidi_mode_for_side(
                normalized_side,
                state.mode,
                timer_minutes=timer_minutes,
            )
            return
        # frosty
        frosty_state = self._frosty_states[normalized_side]
        if frosty_state.mode == "off":
            frosty_state.timer_minutes = timer_minutes
            self._publish_frosty_state_for_side(normalized_side)
            self._publish_thermal_state_for_side(normalized_side)
            return
        await self._send_frosty_mode_for_side(
            normalized_side,
            frosty_state.mode,
            timer_minutes=timer_minutes,
        )

    async def preset_flat(self) -> None:
        await self._send_preset(SleepNumberPresets.FLAT)

    async def preset_zero_g(self) -> None:
        await self._send_preset(SleepNumberPresets.ZERO_G)

    async def preset_anti_snore(self) -> None:
        await self._send_preset(SleepNumberPresets.ANTI_SNORE)

    async def preset_tv(self) -> None:
        await self._send_preset(SleepNumberPresets.TV)

    @property
    def memory_slot_count(self) -> int:
        return int(self.supports_memory_programming)

    @property
    def supports_memory_presets(self) -> bool:
        return self._system_config.get("favorite_preset", "yes") == "yes"

    @property
    def supports_memory_programming(self) -> bool:
        return self._system_config.get("favorite_preset", "yes") == "yes"

    async def preset_memory(self, memory_num: int) -> None:
        """The single native memory is the Favorite preset."""
        if memory_num != 1:
            raise ValueError("Sleep Number exposes only Favorite memory slot 1")
        await self._send_preset("favorite")

    async def program_memory(self, memory_num: int) -> None:
        """Save the selected side's present actuator positions as Favorite."""
        if memory_num != 1:
            raise ValueError("Sleep Number exposes only Favorite memory slot 1")
        head = await self._read_actuator_position("head")
        foot = await self._read_actuator_position("foot")
        await self._send_bamkey_command("ACPS", self._side, "favorite", str(head), str(foot))

    async def _send_preset(self, preset: str) -> None:
        """Send a Fuzion articulation preset with timer=0."""
        await self.async_execute_sleep_number_command(
            "set_target_preset_with_timer",
            {"side": self._side, "target_preset_with_timer": preset, "timer": 0},
        )

    async def _monitor_articulation(self, key: str, parameters: Mapping[str, object]) -> None:
        """Keep motion feedback serialized with its command until it settles."""
        side = str(parameters.get("side", self._side))
        cancel_event = self._coordinator.cancel_command
        saw_progress = False
        async with asyncio.timeout(_MOVEMENT_FEEDBACK_TIMEOUT_SECONDS):
            while True:
                try:
                    await asyncio.wait_for(
                        cancel_event.wait(),
                        timeout=(
                            _HOMING_POLL_INTERVAL_SECONDS
                            if key == "ACHS"
                            else _MICRO_MOVEMENT_POLL_INTERVAL_SECONDS
                            if key == "ASTM"
                            else _MOVEMENT_POLL_INTERVAL_SECONDS
                        ),
                    )
                except TimeoutError:
                    pass
                if cancel_event.is_set():
                    raise asyncio.CancelledError
                if key == "ACHS":
                    state = await self.async_execute_sleep_number_command(
                        "gets_actuator_homing_state", {}
                    )
                    current = state["bed_homing_state"]
                    if current in {"error", "required"}:
                        raise ValueError(f"Sleep Number homing did not complete: {current}")
                    if current == "done":
                        for homing_side in self._feature_sides:
                            await self._read_positions_for_side(homing_side)
                        return
                    continue
                if key in {"ACTS", "ASTM"}:
                    state = await self.async_execute_sleep_number_command(
                        "get_actuator_movement_status", {}
                    )
                    positions = await self._read_positions_for_side(side)
                    actuator = str(parameters["actuator"])
                    moving = state[f"{side}_{actuator}"] == "1"
                    at_target = positions.get(actuator) == parameters["target_actuator_position"]
                else:
                    state = await self.async_execute_sleep_number_command(
                        "get_current_preset", {"side": side}
                    )
                    await self._read_positions_for_side(side)
                    current = state["current_preset"]
                    moving = current == "in_progress"
                    at_target = current == parameters.get(
                        "target_preset", parameters.get("target_preset_with_timer")
                    )
                if moving:
                    saw_progress = True
                elif at_target or saw_progress:
                    return

    async def _read_stopped_positions(self, sides: tuple[str, ...]) -> None:
        """Bound readback after halt without letting the movement cancel suppress it."""
        async with asyncio.timeout(self.profile.response_timeout):
            for side in sides:
                await self._read_positions_for_side(side, cancel_event=asyncio.Event())

    async def _read_actuator_position(
        self, actuator: str, *, side: str | None = None, cancel_event: asyncio.Event | None = None
    ) -> int:
        """Read an actuator position from the selected side."""
        response = await self._send_bamkey_command(
            SleepNumberCommands.GET_ACTUATOR_POSITION,
            side or self._side,
            actuator,
            expected_args=1,
            cancel_event=cancel_event,
        )
        return max(
            _SLEEP_NUMBER_MIN_POSITION,
            min(_SLEEP_NUMBER_MAX_POSITION, int(response[0])),
        )

    async def _read_underbed_light_settings(self) -> tuple[str, int]:
        """Read the current underbed light level and timer."""
        response = await self._send_bamkey_command(
            SleepNumberCommands.GET_UNDERBED_LIGHT_SETTINGS,
            expected_args=2,
        )
        level = self._normalize_underbed_light_level(response[0])
        timer_minutes = max(0, int(response[1]))
        self._store_underbed_light_state(level, timer_minutes)
        return level, timer_minutes

    async def read_light_state(self) -> tuple[StateUpdate, ...]:
        """Read and return the current underbed light state."""
        await self._read_underbed_light_settings()
        return self._underbed_light_updates()

    def _underbed_light_updates(self) -> tuple[StateUpdate, ...]:
        """The last known underbed light state."""
        updates: list[StateUpdate] = []
        if self._underbed_light_level is not None:
            updates.append(UNDER_BED_LIGHTS_ON(self._underbed_light_level != "off"))
            level_value = _SLEEP_NUMBER_LIGHT_LEVEL_TO_VALUE.get(self._underbed_light_level)
            if level_value is not None:
                updates.append(LIGHT_LEVEL(level_value))
        if self._underbed_light_timer_minutes is not None:
            updates += [
                LIGHT_TIMER_MINUTES(self._underbed_light_timer_minutes),
                LIGHT_TIMER_OPTION(
                    self._format_light_timer_option(self._underbed_light_timer_minutes)
                ),
            ]
        return tuple(updates)

    async def _ensure_underbed_light_settings_loaded(self) -> None:
        """Load underbed light settings once before mutating them."""
        if self._underbed_light_level is None or self._underbed_light_timer_minutes is None:
            await self._read_underbed_light_settings()

    async def _apply_underbed_light_settings(
        self,
        *,
        level: str | None = None,
        timer_minutes: int | None = None,
    ) -> None:
        """Apply underbed light settings while preserving the untouched field."""
        await self._ensure_underbed_light_settings_loaded()

        resolved_level = level or self._underbed_light_level or "off"
        resolved_timer = (
            timer_minutes if timer_minutes is not None else self._underbed_light_timer_minutes
        )
        if resolved_timer is None:
            resolved_timer = _SLEEP_NUMBER_DEFAULT_LIGHT_TIMER_MINUTES

        await self._send_bamkey_command(
            SleepNumberCommands.SET_UNDERBED_LIGHT_SETTINGS,
            resolved_level,
            str(resolved_timer),
        )
        self._store_underbed_light_state(resolved_level, resolved_timer)

    def _store_underbed_light_state(self, level: str, timer_minutes: int) -> None:
        """Persist and publish the latest underbed light state."""
        self._underbed_light_level = level
        self._underbed_light_timer_minutes = timer_minutes
        if level != "off":
            self._underbed_light_last_active_level = level

        self.forward_controller_state_updates(
            UNDER_BED_LIGHTS_ON(level != "off"),
            LIGHT_LEVEL(_SLEEP_NUMBER_LIGHT_LEVEL_TO_VALUE.get(level)),
            LIGHT_TIMER_MINUTES(timer_minutes),
            LIGHT_TIMER_OPTION(self._format_light_timer_option(timer_minutes)),
        )

    async def _read_bed_presence_states(self) -> dict[str, str]:
        """Read and publish occupancy state for both sides in one BAMG request."""
        await self._ensure_bed_presence_channel_primed()

        grouped_response = await self._send_bamkey_raw_response(
            SleepNumberCommands.MULTIPLE_BAMKEYS_VIA_JSON,
            json.dumps(
                [
                    {"bamkey": SleepNumberCommands.GET_BED_PRESENCE, "args": side}
                    for side in _SLEEP_NUMBER_BED_PRESENCE_QUERY_SIDES
                ],
                separators=(",", ":"),
            ),
        )
        try:
            self._parse_bamkey_response("BAMG", grouped_response, 1)
        except BamkeyNotSupportedError:
            # The grouped transport falls back only for unknown BAMKEY.
            states: dict[str, str] = {}
            for side in _SLEEP_NUMBER_BED_PRESENCE_QUERY_SIDES:
                response = await self._send_bamkey_command("LBPG", side, expected_args=1)
                states[side] = response[0]
            return self._publish_bed_presence_states(states)
        return self._publish_bed_presence_states(
            self._parse_grouped_bed_presence_response(grouped_response)
        )

    def _publish_bed_presence_states(self, states: dict[str, str]) -> dict[str, str]:
        """Normalize and publish Sleep Number bed-presence state for both sides."""
        normalized_states = {
            side: self._normalize_bed_presence(value) for side, value in states.items()
        }
        self._bed_presence_states = normalized_states
        self._bed_presence_state = normalized_states[self._side]
        self.forward_controller_state_updates(
            BED_PRESENCE(self._bed_presence_state),
            BED_PRESENCE_SIDE(self._side),
            sided(BED_PRESENCE, "left")(normalized_states[SLEEP_NUMBER_VARIANT_LEFT]),
            sided(BED_PRESENCE, "right")(normalized_states[SLEEP_NUMBER_VARIANT_RIGHT]),
        )
        return normalized_states

    def _store_sleep_number_setting_for_side(self, side: str, value: int) -> None:
        """Persist and publish a side-specific Sleep Number setting."""
        normalized_side = self._require_side(side)
        self._sleep_number_settings[normalized_side] = value
        updates = [sided(SLEEP_NUMBER, normalized_side)(value)]
        if normalized_side == self._side:
            self._sleep_number_setting = value
            updates += [SLEEP_NUMBER(value), SLEEP_NUMBER_SIDE(self._side)]
        self.forward_controller_state_updates(*updates)

    def _store_footwarming_present_for_side(self, side: str, present: bool) -> None:
        """Persist and publish footwarming presence for one side."""
        normalized_side = self._require_side(side)
        self._footwarming_states[normalized_side].present = present
        updates = [sided(FOOTWARMING_PRESENT, normalized_side)(present)]
        if normalized_side == self._side:
            self._footwarming_present = present
            updates.append(FOOTWARMING_PRESENT(present))
        self.forward_controller_state_updates(*updates)

    def _store_footwarming_state_for_side(
        self,
        side: str,
        level: str,
        remaining_minutes: int,
        total_remaining_minutes: int,
        *,
        selected_timer_minutes: int | None = None,
    ) -> None:
        """Persist and publish footwarming state for one side.

        Mirrors the Frosty and Heidi stores: only an explicit
        ``selected_timer_minutes`` updates the cached user selection. The
        countdown is kept separately in ``remaining_minutes`` and
        ``total_remaining_minutes``.
        """
        normalized_side = self._require_side(side)
        state = self._footwarming_states[normalized_side]
        state.level = level
        state.remaining_minutes = remaining_minutes
        state.total_remaining_minutes = total_remaining_minutes
        if selected_timer_minutes is not None:
            state.timer_minutes = selected_timer_minutes
        if level != "off":
            state.last_active_level = level
        self._publish_footwarming_state_for_side(normalized_side)

    def _publish_footwarming_state_for_side(self, side: str) -> None:
        """Publish the cached footwarming state for one side."""
        normalized_side = self._require_side(side)
        state = self._footwarming_states[normalized_side]
        own_side = normalized_side == self._side
        updates: list[StateUpdate] = []
        updates += sided_updates(
            FOOTWARMING_PRESENT, normalized_side, state.present, unsided=own_side
        )
        updates += sided_updates(
            FOOTWARMING_HVAC_MODE,
            normalized_side,
            "heat" if state.level != "off" else "off",
            unsided=own_side,
        )
        updates += sided_updates(
            FOOTWARMING_PRESET,
            normalized_side,
            None if state.level == "off" else state.level,
            unsided=own_side,
        )
        updates += sided_updates(FOOTWARMING_LEVEL, normalized_side, state.level, unsided=own_side)
        updates += sided_updates(
            FOOTWARMING_REMAINING_TIME_MINUTES,
            normalized_side,
            state.remaining_minutes,
            unsided=own_side,
        )
        updates += sided_updates(
            FOOTWARMING_TOTAL_REMAINING_TIME_MINUTES,
            normalized_side,
            state.total_remaining_minutes,
            unsided=own_side,
        )
        updates += sided_updates(
            FOOTWARMING_TIMER_OPTION,
            normalized_side,
            self._format_thermal_timer_option(state.timer_minutes),
            unsided=own_side,
        )
        if own_side:
            self._footwarming_present = state.present
            self._footwarming_level = state.level
            self._footwarming_remaining_time_minutes = state.remaining_minutes
            self._footwarming_total_remaining_time_minutes = state.total_remaining_minutes
            self._footwarming_timer_minutes = state.timer_minutes
            self._footwarming_last_active_level = state.last_active_level
        self.forward_controller_state_updates(*updates)

    def _store_frosty_present_for_side(self, side: str, present: bool) -> None:
        """Persist and publish Frosty presence for one side."""
        normalized_side = self._require_side(side)
        self._frosty_states[normalized_side].present = present
        if normalized_side == self._side:
            self._frosty_present = present
            self.forward_controller_state_updates(FROSTY.present(present))
        self._publish_thermal_state_for_side(normalized_side)

    def _store_frosty_state(
        self,
        mode: str,
        remaining_minutes: int,
        *,
        selected_timer_minutes: int | None = None,
    ) -> None:
        """Persist and publish Frosty (cooling module) state.

        ``selected_timer_minutes`` is the user-selected duration that should
        be used for resume-on. ``remaining_minutes`` is the live countdown
        from CLMG and is intentionally NOT used to overwrite the selection,
        otherwise the cached timer would drift to non-canonical values like
        "1 hr 47 min" and ``turn_thermal_on`` would resume the shortened
        countdown.
        """
        self._store_frosty_state_for_side(
            self._side,
            mode,
            remaining_minutes,
            selected_timer_minutes=selected_timer_minutes,
        )

    def _store_frosty_state_for_side(
        self,
        side: str,
        mode: str,
        remaining_minutes: int,
        *,
        selected_timer_minutes: int | None = None,
    ) -> None:
        """Persist and publish Frosty state for one side."""
        normalized_side = self._require_side(side)
        state = self._frosty_states[normalized_side]
        state.mode = mode
        state.remaining_minutes = remaining_minutes
        if selected_timer_minutes is not None:
            state.timer_minutes = selected_timer_minutes
        if mode != "off":
            preset = _FROSTY_MODE_TO_COOLING_PRESET.get(mode)
            if preset is not None:
                state.last_active_preset = preset
        self._publish_frosty_state_for_side(normalized_side)
        self._publish_thermal_state_for_side(normalized_side)

    def _publish_frosty_state_for_side(self, side: str) -> None:
        """Publish the cached Frosty state under the legacy keys for one side."""
        normalized_side = self._require_side(side)
        state = self._frosty_states[normalized_side]
        if normalized_side != self._side:
            return
        preset = _FROSTY_MODE_TO_COOLING_PRESET.get(state.mode)
        self._frosty_present = state.present
        self._frosty_mode = state.mode
        self._frosty_remaining_time_minutes = state.remaining_minutes
        self._frosty_timer_minutes = state.timer_minutes
        self._frosty_last_active_preset = state.last_active_preset
        self.forward_controller_state_updates(
            FROSTY.present(state.present),
            FROSTY.hvac_mode(_THERMAL_HVAC_COOL if state.mode != "off" else _THERMAL_HVAC_OFF),
            FROSTY.preset(preset),
            FROSTY.mode(state.mode),
            FROSTY.remaining_time_minutes(state.remaining_minutes),
            FROSTY.timer_option(self._format_thermal_timer_option(state.timer_minutes)),
        )

    def _store_heidi_present_for_side(self, side: str, present: bool) -> None:
        """Persist and publish Heidi presence for one side."""
        normalized_side = self._require_side(side)
        self._heidi_states[normalized_side].present = present
        if normalized_side == self._side:
            self._heidi_present = present
            self.forward_controller_state_updates(HEIDI.present(present))
        self._publish_thermal_state_for_side(normalized_side)

    def _store_heidi_state(
        self,
        mode: str,
        remaining_minutes: int,
        *,
        selected_timer_minutes: int | None = None,
    ) -> None:
        """Persist and publish Heidi (core temperature module) state.

        Same rationale as ``_store_frosty_state``: keep the user-selected
        timer separate from the live countdown so it never drifts. The
        per-direction resume caches (``_heidi_last_active_heating_preset``
        / ``_heidi_last_active_cooling_preset``) are populated here so a
        failed BLE write cannot leave them ahead of the bed.
        """
        self._store_heidi_state_for_side(
            self._side,
            mode,
            remaining_minutes,
            selected_timer_minutes=selected_timer_minutes,
        )

    def _store_heidi_state_for_side(
        self,
        side: str,
        mode: str,
        remaining_minutes: int,
        *,
        selected_timer_minutes: int | None = None,
    ) -> None:
        """Persist and publish Heidi state for one side."""
        normalized_side = self._require_side(side)
        state = self._heidi_states[normalized_side]
        state.mode = mode
        state.remaining_minutes = remaining_minutes
        if selected_timer_minutes is not None:
            state.timer_minutes = selected_timer_minutes
        if mode != "off":
            hvac_mode, preset = self._heidi_hvac_and_preset(mode)
            if preset is not None:
                state.last_active_hvac = hvac_mode
                if hvac_mode == _THERMAL_HVAC_HEAT:
                    state.last_active_heating_preset = preset
                elif hvac_mode == _THERMAL_HVAC_COOL:
                    state.last_active_cooling_preset = preset
        self._publish_heidi_state_for_side(normalized_side)
        self._publish_thermal_state_for_side(normalized_side)

    def _publish_heidi_state_for_side(self, side: str) -> None:
        """Publish the cached Heidi state under the legacy keys for one side."""
        normalized_side = self._require_side(side)
        state = self._heidi_states[normalized_side]
        if normalized_side != self._side:
            return
        hvac_mode, preset = self._heidi_hvac_and_preset(state.mode)
        self._heidi_present = state.present
        self._heidi_mode = state.mode
        self._heidi_remaining_time_minutes = state.remaining_minutes
        self._heidi_timer_minutes = state.timer_minutes
        self._heidi_last_active_hvac = state.last_active_hvac
        self._heidi_last_active_heating_preset = state.last_active_heating_preset
        self._heidi_last_active_cooling_preset = state.last_active_cooling_preset
        self.forward_controller_state_updates(
            HEIDI.present(state.present),
            HEIDI.hvac_mode(hvac_mode),
            HEIDI.preset(preset),
            HEIDI.mode(state.mode),
            HEIDI.remaining_time_minutes(state.remaining_minutes),
            HEIDI.timer_option(self._format_thermal_timer_option(state.timer_minutes)),
        )

    def _publish_thermal_state_for_side(self, side: str) -> None:
        """Publish unified thermal climate state for one side."""
        normalized_side = self._require_side(side)
        state = self.get_thermal_state_for_side(normalized_side)
        resume_preset_cool = self.get_thermal_resume_preset_for_side(
            normalized_side,
            _THERMAL_HVAC_COOL,
        )
        resume_preset_heat = (
            self.get_thermal_resume_preset_for_side(
                normalized_side,
                _THERMAL_HVAC_HEAT,
            )
            if state["supports_heating"]
            else None
        )
        own_side = normalized_side == self._side
        updates: list[StateUpdate] = []
        updates += sided_updates(
            THERMAL_BACKEND, normalized_side, state["backend"], unsided=own_side
        )
        updates += sided_updates(
            THERMAL_PRESENT, normalized_side, state["present"], unsided=own_side
        )
        updates += sided_updates(
            THERMAL_HVAC_MODE, normalized_side, state["hvac_mode"], unsided=own_side
        )
        updates += sided_updates(
            THERMAL_PRESET, normalized_side, state["preset_mode"], unsided=own_side
        )
        updates += sided_updates(
            THERMAL_RESUME_PRESET_COOL, normalized_side, resume_preset_cool, unsided=own_side
        )
        updates += sided_updates(
            THERMAL_RESUME_PRESET_HEAT, normalized_side, resume_preset_heat, unsided=own_side
        )
        updates += sided_updates(THERMAL_MODE, normalized_side, state["mode"], unsided=own_side)
        updates += sided_updates(
            THERMAL_REMAINING_TIME_MINUTES,
            normalized_side,
            state["remaining_time_minutes"],
            unsided=own_side,
        )
        updates += sided_updates(
            THERMAL_TIMER_OPTION, normalized_side, state["timer_option"], unsided=own_side
        )
        updates += sided_updates(
            THERMAL_SUPPORTS_HEATING, normalized_side, state["supports_heating"], unsided=own_side
        )
        self.forward_controller_state_updates(*updates)

    async def _ensure_notifications_started(self) -> None:
        """Ensure the bamkey response channel is subscribed."""
        if not self._notify_started:
            await self.start_notify(self._notify_callback)

    async def _ensure_bed_presence_channel_primed(self) -> None:
        """Prime the BLE side channels Sleep Number needs before LBPG polls."""
        if self._bed_presence_channel_primed:
            return

        await self._ensure_notifications_started()
        self._bed_presence_channel_primed = True

    async def _send_bamkey_command(
        self,
        bamkey: str,
        *args: str,
        expected_args: int = 0,
        cancel_event: asyncio.Event | None = None,
    ) -> list[str]:
        """Send a bamkey command and parse the matching response."""
        raw_response = await self._send_bamkey_raw_response(
            bamkey,
            *args,
            cancel_event=cancel_event,
        )
        return self._parse_bamkey_response(bamkey, raw_response, expected_args)

    async def _send_bamkey_raw_response(
        self,
        bamkey: str,
        *args: str,
        cancel_event: asyncio.Event | None = None,
    ) -> str:
        """Send a bamkey command and return the raw response text."""
        with self._link.operation(self, self.profile) as link:
            async with self._transaction_lock:
                self._link.check(self, self.profile, link)
                return await self._send_bamkey_transaction(bamkey, *args, cancel_event=cancel_event)

    async def _settle_cancelled_replies(self, *, halt: bool, cancel: asyncio.Event) -> None:
        """Resubscribing on a retained connection does not cancel its replies."""
        loop = asyncio.get_running_loop()
        while self._cancelled_replies:
            pending = self._cancelled_replies[0]
            if (
                pending.client is not self.client
                or pending.session != self._session_uuid
                or pending.deadline <= loop.time()
            ):
                self._cancelled_replies.popleft()
                continue
            if halt:
                return
            # Do not risk losing an ordinary command's only ACK to a missed
            # reply. A halt must go on the wire without waiting for this one.
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout_at(pending.deadline):
                    await cancellable(pending.received.wait(), cancel)

    async def _send_bamkey_transaction(
        self,
        bamkey: str,
        *args: str,
        cancel_event: asyncio.Event | None = None,
    ) -> str:
        link = self._link.capture(self, self.profile)
        effective_cancel = cancel_event or self._coordinator.cancel_command
        if effective_cancel.is_set():
            if bamkey not in _PREPARATION_KEYS and cancel_event is None:
                note_frame_skipped()
            raise asyncio.CancelledError

        await self._ensure_notifications_started()
        try:
            await self._settle_cancelled_replies(
                halt=bamkey in _STOP_COMMANDS, cancel=effective_cancel
            )
            if effective_cancel.is_set():
                raise asyncio.CancelledError
        except asyncio.CancelledError:
            if bamkey not in _PREPARATION_KEYS and cancel_event is None:
                note_frame_skipped()
            raise
        self._link.check(self, self.profile, link)
        loop = asyncio.get_running_loop()
        session = self._session_uuid

        frame = self.profile.command(bamkey, *args)
        client = self.client
        if client is None:
            raise ConnectionError("Not connected to bed")
        characteristic = client.services.get_characteristic(SLEEP_NUMBER_BAMKEY_CHAR_UUID)
        if characteristic is None:
            raise BleakError("Sleep Number BamKey characteristic is missing")
        if "write-without-response" not in characteristic.properties:
            raise BleakError(
                "Sleep Number command characteristic has no write-without-response property"
            )
        # Respect the backend's ATT write capacity. Each frame is sent once;
        # retrying an individual chunk would corrupt the peripheral accumulator.
        chunk_size = characteristic.max_write_without_response_size

        started = asyncio.Event()
        caller = asyncio.current_task()
        reply_due: float | None = None

        async def write_frame() -> None:
            nonlocal reply_due
            async with asyncio.timeout(self.profile.write_timeout):
                async with self.ble_lock:
                    for offset in range(0, len(frame), chunk_size):
                        self._link.check(self, self.profile, link)
                        if (
                            client.services.get_characteristic(SLEEP_NUMBER_BAMKEY_CHAR_UUID)
                            is not characteristic
                            or "write-without-response" not in characteristic.properties
                        ):
                            raise ConnectionError("Sleep Number command characteristic changed")
                        if offset == 0 and (
                            effective_cancel.is_set()
                            or cancel_event is None
                            and caller is not None
                            and caller.cancelling()
                        ):
                            if bamkey not in _PREPARATION_KEYS:
                                note_frame_skipped()
                            raise asyncio.CancelledError
                        chunk = frame[offset : offset + chunk_size]
                        self._record_command_trace(
                            SLEEP_NUMBER_BAMKEY_CHAR_UUID,
                            chunk,
                            response=False,
                            command_origin=bamkey,
                            characteristic=characteristic,
                        )
                        started.set()
                        if bamkey in _MOVEMENT_COMMANDS:
                            self._link.note_control_started()
                        if offset + len(chunk) == len(frame):
                            # A hint can arrive while queued or between chunks.
                            # Only the final chunk can trigger this command's reply.
                            self._drain_readback_hint_queue()
                        await client.write_gatt_char(
                            SLEEP_NUMBER_BAMKEY_CHAR_UUID, chunk, response=False
                        )
                        if bamkey not in _PREPARATION_KEYS:
                            note_frame_written(effective_cancel)
                        else:
                            note_write_not_counted()
                    reply_due = loop.time() + self.profile.response_timeout

        async def read_response() -> str:
            nonlocal reply_due
            deadline = asyncio.timeout_at(reply_due)
            try:
                async with deadline:
                    await self._readback_hint_queue.get()
                    reply_due = None
                    return await self._read_bamkey_response_after_hint(
                        remaining_timeout=_BAMKEY_RESPONSE_TIMEOUT,
                        cancel_event=effective_cancel,
                    )
            except TimeoutError as err:
                if deadline.expired() and reply_due is not None:
                    raise ReplyTimeout("Sleep Number response deadline expired") from err
                raise

        try:
            await finish_frame(
                asyncio.create_task(write_frame()),
                started,
                cancellable_before_start=cancel_event is None,
                required=bamkey not in _PREPARATION_KEYS,
            )
            response = await cancellable(read_response(), effective_cancel)
        except asyncio.CancelledError:
            # Hints identify the session, not the command. Reserve one for
            # each complete write still awaiting a reply, even during STOP.
            if (
                reply_due is not None
                and self._readback_hint_queue.empty()
                and link.client.is_connected
            ):
                self._cancelled_replies.append(_CancelledReply(link.client, session, reply_due))
            raise
        self._link.check(self, self.profile, link)
        return response

    def _drain_readback_hint_queue(self) -> None:
        """Discard stale readback hints before sending a new command."""
        while not self._readback_hint_queue.empty():
            self._readback_hint_queue.get_nowait()

    async def _read_bamkey_response_after_hint(
        self,
        *,
        remaining_timeout: float,
        cancel_event: asyncio.Event,
    ) -> str:
        """Read the BamKey characteristic after a notification indicates fresh data."""
        link = self._link.capture(self, self.profile)
        client = link.client

        buffer = bytearray()
        async with asyncio.timeout(remaining_timeout):
            while True:
                if cancel_event.is_set():
                    raise asyncio.CancelledError
                async with self.ble_lock:
                    self._link.check(self, self.profile, link)
                    chunk = bytes(await client.read_gatt_char(SLEEP_NUMBER_BAMKEY_CHAR_UUID))
                    self._link.check(self, self.profile, link)
                if not chunk:
                    raise ValueError("Sleep Number returned an empty blob fragment")
                buffer.extend(chunk)
                if len(buffer) < _BAMKEY_BLOB_HEADER_LENGTH:
                    continue
                if not buffer.startswith(_BAMKEY_BLOB_PREAMBLE):
                    raise ValueError("Sleep Number response is missing the Fuzion preamble")
                total = struct.unpack("<I", buffer[6:10])[0]
                if total < _BAMKEY_BLOB_MIN_LENGTH or len(buffer) > total:
                    raise ValueError("Sleep Number response has an invalid blob length")
                if len(buffer) == total:
                    return self._parse_bamkey_blob(bytes(buffer))

    def _parse_bamkey_response(
        self, bamkey: str, raw_response: str, expected_args: int
    ) -> list[str]:
        if raw_response.startswith("FAIL:0"):
            raise BamkeyNotSupportedError(f"{bamkey} failed: unknown bamkey")
        if raw_response.startswith("FAIL:1"):
            raise TimeoutError(f"{bamkey} failed: device timeout")
        if raw_response.startswith("FAIL:"):
            raise ValueError(f"{bamkey} failed: generic protocol error")
        return codec.bamkey_values(raw_response, expected_args)

    def _handle_bamkey_notification(self, _sender: object, data: bytearray) -> None:
        """Decode bamkey notifications into the response queue."""
        raw = bytes(data)
        self.forward_raw_notification(SLEEP_NUMBER_BAMKEY_CHAR_UUID, raw)

        if (
            self._session_uuid is not None
            and len(raw) == 16
            and raw in (self._session_uuid, bytes(16))
        ):
            self._queue_readback_hint()

    def _queue_readback_hint(self) -> None:
        """Queue a notification hint that the BamKey characteristic should be read."""
        if self._cancelled_replies:
            self._cancelled_replies.popleft().received.set()
            return
        self._readback_hint_queue.put_nowait(None)

    @staticmethod
    def _format_bamkey_command(bamkey: str, *args: str) -> str:
        """Format a bamkey request payload."""
        return f"{bamkey} {' '.join(args)}"

    _build_bamkey_blob = staticmethod(codec.fuzion)

    _parse_bamkey_blob = staticmethod(codec.parse_fuzion)

    def _parse_grouped_bed_presence_response(self, response: str) -> dict[str, str]:
        """Extract both LBPG results from a grouped BAMG response."""
        try:
            values = codec.grouped_values(response)
        except json.JSONDecodeError as err:
            raise ValueError(f"Invalid Sleep Number BAMG response: {response}") from err

        if not isinstance(values, list) or len(values) != len(
            _SLEEP_NUMBER_BED_PRESENCE_QUERY_SIDES
        ):
            raise ValueError(f"Unexpected Sleep Number BAMG bed-presence response: {response}")

        states: dict[str, str] = {}
        for side, value in zip(_SLEEP_NUMBER_BED_PRESENCE_QUERY_SIDES, values, strict=True):
            if value is None:
                raise ValueError(f"Sleep Number BAMG bed-presence query failed: {value}")
            states[side] = value
        return states

    @staticmethod
    def _motor_to_actuator(motor: str) -> str:
        """Map integration motor keys to Fuzion actuator names."""
        normalized = motor.lower()
        if normalized in {"back", "head"}:
            return "head"
        if normalized in {"legs", "feet"}:
            return "foot"
        raise ValueError(f"Unsupported Sleep Number motor: {motor}")

    @staticmethod
    def _normalize_bed_presence(value: str) -> str:
        """Normalize LBPG responses to in/out/unknown."""
        normalized = value.strip().lower()
        if normalized in {"in", "out", "unknown"}:
            return normalized
        raise ValueError(f"Unsupported Sleep Number bed presence value: {value}")

    @staticmethod
    def _presence_state_to_bool(value: str) -> bool | None:
        """Convert a normalized Sleep Number presence state into a boolean."""
        if value == "in":
            return True
        if value == "out":
            return False
        return None

    @staticmethod
    def _normalize_sleep_number_setting(value: int) -> int:
        """Clamp and snap a Sleep Number setting to the supported range."""
        bounded = max(_SLEEP_NUMBER_SLEEP_SETTING_MIN, min(_SLEEP_NUMBER_SLEEP_SETTING_MAX, value))
        rounded_steps = round(
            (bounded - _SLEEP_NUMBER_SLEEP_SETTING_MIN) / _SLEEP_NUMBER_SLEEP_SETTING_STEP
        )
        return _SLEEP_NUMBER_SLEEP_SETTING_MIN + (rounded_steps * _SLEEP_NUMBER_SLEEP_SETTING_STEP)

    @staticmethod
    def _normalize_underbed_light_level(value: str) -> str:
        """Normalize UBLG/UBLS level values."""
        normalized = value.strip().lower()
        if normalized in _SLEEP_NUMBER_LIGHT_LEVEL_TO_VALUE:
            return normalized
        raise ValueError(f"Unsupported Sleep Number light level: {value}")

    @staticmethod
    def _normalize_footwarming_level(value: str) -> str:
        """Normalize a footwarming level string."""
        normalized = value.strip().lower()
        if normalized == "off" or normalized in _SLEEP_NUMBER_FOOTWARMING_LEVELS:
            return normalized
        raise ValueError(f"Unsupported Sleep Number footwarming level: {value}")

    @staticmethod
    def _normalize_frosty_mode(value: str) -> str:
        """Normalize a raw Frosty (cooling module) mode string.

        The Cooling Module only supports 4 modes: off, cooling_pull_low,
        cooling_pull_med, cooling_pull_high.
        """
        normalized = value.strip().lower()
        if normalized == "off" or normalized in _FROSTY_COOLING_PRESET_TO_MODE.values():
            return normalized
        raise ValueError(f"Unsupported Sleep Number frosty mode: {value}")

    @staticmethod
    def _normalize_heidi_mode(value: str) -> str:
        """Normalize a raw Heidi (core temperature module) mode string.

        Heidi supports off, cooling_pull_* (low/med/high), cooling_push_high,
        and heating_push_* (low/med/high).
        """
        normalized = value.strip().lower()
        if (
            normalized == "off"
            or normalized in _HEIDI_COOLING_MODES
            or normalized in _HEIDI_HEATING_MODES
        ):
            return normalized
        raise ValueError(f"Unsupported Sleep Number heidi mode: {value}")

    @staticmethod
    def _format_light_timer_option(minutes: int) -> str:
        """Format a timer value in minutes for Home Assistant select entities."""
        if minutes <= 0:
            return "Off"
        if minutes == 60:
            return "1 hr"
        if minutes == 120:
            return "2 hr"
        if minutes == 180:
            return "3 hr"
        return f"{minutes} min"

    @staticmethod
    def _parse_light_timer_option(timer_option: str) -> int:
        """Parse a Home Assistant light timer option into minutes."""
        normalized = timer_option.strip().lower()
        if normalized == "off":
            return 0
        option_map = {
            "15 min": 15,
            "30 min": 30,
            "45 min": 45,
            "1 hr": 60,
            "2 hr": 120,
            "3 hr": 180,
        }
        if normalized in option_map:
            return option_map[normalized]
        raise ValueError(f"Unsupported Sleep Number light timer option: {timer_option}")

    @staticmethod
    def _format_thermal_timer_option(minutes: int) -> str:
        """Format a Sleep Number thermal timer value for Home Assistant selects."""
        if minutes <= 0:
            return "Off"
        if minutes < 60:
            return f"{minutes} min"
        hours, remainder = divmod(minutes, 60)
        if remainder:
            return f"{hours} hr {remainder} min"
        return f"{hours} hr"

    @staticmethod
    def _parse_thermal_timer_option(timer_option: str) -> int:
        """Parse a Home Assistant cooling/heating timer option into minutes."""
        return SleepNumberController._parse_timer_option_from(
            timer_option, _SLEEP_NUMBER_THERMAL_TIMER_OPTIONS
        )

    @staticmethod
    def _parse_footwarming_timer_option(timer_option: str) -> int:
        """Parse a Home Assistant footwarming timer option into minutes."""
        return SleepNumberController._parse_timer_option_from(
            timer_option, _SLEEP_NUMBER_FOOTWARMING_TIMER_OPTIONS
        )

    @staticmethod
    def _parse_timer_option_from(timer_option: str, options: tuple[int, ...]) -> int:
        """Parse a timer display string against a specific set of allowed values."""
        normalized = timer_option.strip().lower()
        if normalized == "off":
            return 0
        option_map = {
            SleepNumberController._format_thermal_timer_option(minutes).lower(): minutes
            for minutes in options
        }
        if normalized in option_map:
            return option_map[normalized]
        raise ValueError(f"Unsupported Sleep Number timer option: {timer_option}")


async def build_controller(ctx: BuildContext) -> SleepNumberController:
    """Build the controller for the selected side."""
    side = ctx.variant or VARIANT_AUTO
    if side not in {VARIANT_AUTO, SLEEP_NUMBER_VARIANT_LEFT, SLEEP_NUMBER_VARIANT_RIGHT}:
        _LOGGER.debug("Unknown Sleep Number side variant %s, defaulting to auto", side)
        side = VARIANT_AUTO
    return SleepNumberController(ctx.coordinator, side=side)
