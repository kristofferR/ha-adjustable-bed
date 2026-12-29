"""SUTA's data-driven BED controller with one fenced physical BLE session."""

from __future__ import annotations

import asyncio
import inspect
import logging
import re
import struct
from collections import Counter
from collections.abc import Callable, Generator, Mapping
from contextlib import AbstractContextManager, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from functools import cached_property, partial
from heapq import merge
from itertools import chain, pairwise
from time import monotonic
from typing import TYPE_CHECKING, Any, Final

from bleak.exc import BleakError
from homeassistant.components.binary_sensor import BinarySensorDeviceClass
from homeassistant.util import dt as dt_util

from ...alarm import AlarmCapability, AlarmRequest
from ...app_session import app_session
from ...card import CARD_HIDDEN, CARD_MASSAGE
from ...codec import suta as codec
from ...command_scheduler import (
    CommandKind,
    CommandOutcome,
    Delivery,
    admit_frame,
    command_frames_counted,
    current_command_context,
    delivered,
    note_frame_skipped,
    note_frame_written,
)
from ...const import CONF_BLE_DEVICE_NAME, CONF_SIDE, PAIR_SIDES, SUTA_VARIANT_32337
from ...controller_state import ControllerState, StateKey, StateUpdate
from ...execution import ExecutionCapabilities
from ...profiles.suta import (
    BINARY,
    CURRENT_SHARED,
    FLAT_EFFECT,
    SHARED,
    SHORT_NAME,
    SNORE_EFFECT,
    YOGA_BED_PROFILE,
    Command,
    SutaProfile,
    can_use_pair_side,
    profile_for_name,
    service_for_name,
)
from ...state_keys import UNDER_BED_LIGHTS_ON, massage_intensity
from ..base import CONTROLLER_GESTURE_RELEASE, BedController
from ..cancellation import attempt_all, settled
from ..catalog_buttons import Kind, catalog_button, unique_buttons
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerHoldSpec,
    ControllerMotorHoldSpec,
    ControllerNumberSpec,
    ControllerSelectSpec,
    ControllerStateBinarySensorSpec,
    ControllerStateSensorSpec,
    ControllerSwitchSpec,
    MotorControlSpec,
)
from ..lifecycle import ControllerSession
from . import feedback
from .receive import TextReceiver, moon, temp

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ...command_scheduler import CommandContext
    from ...coordinator import AdjustableBedCoordinator
    from ..builder import BuildContext

# The shared command that sets the bed clock; the Set bed clock action owns it.
CLOCK_COMMAND: Final = "set_date"
LEFT_SETPOINT: Final = StateKey[int | None]("suta_left_setpoint")
RIGHT_SETPOINT: Final = StateKey[int | None]("suta_right_setpoint")
HEATING_ON: Final = StateKey[bool | None]("suta_heating_on")
HEATING_LIGHT_ON: Final = StateKey[bool | None]("suta_heating_light_on")
LOCKED: Final = StateKey[bool | None]("suta_locked")
_LOCK_COMMANDS: Final = ("set_lock_on", "set_lock_off")
_CLICK_LOCK_PANELS: Final = frozenset({
    "MattressControllerB207Fragment", "MattressControllerB702Fragment",
})
_HEATING_TIMERS: Final = (6, 8, 10)
HEATING_TIMER: Final = {
    side: StateKey[str | None](f"suta_side_{side}_heating_timer") for side in (1, 2)
}
AUTOMATIC_ADJUSTMENT: Final = {
    side: StateKey[bool | None](f"suta_side_{side}_automatic_adjustment") for side in (1, 2)
}
_SIDE_NAMES: Final = {1: "Left", 2: "Right"}
# Each step command sets its zone's level (00 is off), so they are massage numbers.
_MASSAGE_STEPS: Final = {"head": "mass_head_dt", "foot": "mass_foot_dt", "all": "mass_head_lv"}
# MOON's per-side massage strength, 1-3; the bed reports it in its full state.
MASSAGE_STRENGTH: Final = {
    side: StateKey[int | None](f"suta_side_{side}_massage_strength") for side in (1, 2)
}
MASSAGE_TIMER: Final = {
    side: StateKey[str | None](f"suta_side_{side}_massage_timer") for side in (1, 2)
}
# MOON's per-side massage timers, in minutes; the bed reports 0 when massage is off.
_MASSAGE_TIMERS: Final = (10, 20, 30)
_FAN_ZONES: Final = ("back", "waist")
_FAN_SLOT: Final = "f260_fans"
_FAN_LEVEL: Final = {zone: StateKey[int | None](f"suta_fan_{zone}_level") for zone in _FAN_ZONES}
_FAN_TIMER: Final = {zone: StateKey[int | None](f"suta_fan_{zone}_timer") for zone in _FAN_ZONES}
_FAN_DIRECTION: Final = StateKey[str | None]("suta_fan_direction")
_DELETE_ALARM: Final = re.compile(r"([0-6])((?:[01][0-9]|2[0-3])[0-5][0-9])\Z")
# Entity labels from the app's own button text. Keys absent here and from the
# standard buttons are reachable only through the SUTA action.
_TEXT_LABELS: Final = {
    "beep_enable": "Enable beep",
    "both_open_all": "Open all",
    "both_close_all": "Close all",
    "mode_open_bk": "Open back",
    "mode_close_bk": "Close back",
    "mode_open_hd": "Open head",
    "mode_close_hd": "Close head",
    "mode_open_ft": "Open foot",
    "mode_close_ft": "Close foot",
    "mode_m8": "M8",
    "mode_bed": "Bed",
    "mode_bed_flat": "Bed flat",
    "mode_chair": "Chair",
    "mode_sofa": "Sofa",
    "mode_sofa_bed": "Sofa bed",
    "mode_swing": "Swing",
    "mode_pilates": "Pilates",
    "mode_read": "Read",
    "mode_prone": "Prone position",
    "mode_lateral": "Side-lying position",
    "mode_supine": "Supine position",
    "mode_both_pull": "Pull",
    "mode_both_yoga": "Yoga",
    "both_set_tv": "Save TV position",
    "both_set_snore": "Save anti-snore position",
    "set_mode_zerog": "Save zero-gravity position",
    "mode_set_pilates": "Save Pilates position",
    "mode_set_read": "Save read position",
    "reset_on": "Reset",
    "fan_stop": "Stop fans",
    # B702 places BOTT under its storage icon, beside separate back+foot keys.
    "ctrl_bott_up": "Storage lift up",
    "ctrl_bott_down": "Storage lift down",
}
# What the app draws for TWO where it isn't back and foot together.
_TWO_LABELS: Final = {
    "MattressControllerB207Fragment": "Storage lift",
    "MattressControllerB402Fragment": "Storage lift",
    "MattressControllerB301CFragment": "Sofa travel",
    "MattressControllerB603Fragment": "Bed height",
    "MattressControllerB604Fragment": "Bed height",
}
# On these two the HEAD and T/L keys tilt the whole frame from either end.
_TILTING_FRAMES: Final = frozenset(
    {"MattressControllerB603Fragment", "MattressControllerB604Fragment"}
)
# Cycled steps: DT and fan 00 stops the zone, other values are app steps 1-3.
_STEP_ZONES: Final = {
    "mode_fans_top_dt": "Top fan",
    "mode_fans_middle_dt": "Middle fan",
    "mode_fans_bottom_dt": "Bottom fan",
    "mode_fans_all_on_dt": "All fans",
}
_BINARY_LABELS: Final = {
    "waist_massage": "waist massage",
    "back_massage": "back massage",
    "leg_massage": "leg massage",
    "surge_massage": "surge massage",
    "undulate_massage": "undulating massage",
}
_ADAPTIVE_MODES: Final = (4, 5, 6, 7, 14)
# Queries run after connect; switches replace the on/off binary pairs.
_BINARY_WITHOUT_BUTTON: Final = frozenset({
    "temperature_setpoint", "current_mattress_state", "mattress_temperature", "firmware_version",
    "temperature_controller_state", "heating_power", "heating_light", "automatic_adjustment_switch",
})
_LOGGER = logging.getLogger(__name__)
WRITE_TIMEOUT: Final = 5.0  # HA transport bound, not a firmware timing claim.


@dataclass(frozen=True, slots=True)
class Link:
    client: BleakClient
    write: BleakGATTCharacteristic
    notifications: tuple[BleakGATTCharacteristic, ...]
    owner: AdjustableBedCoordinator
    response: bool


@dataclass(frozen=True, slots=True)
class Request:
    action: str
    suffix: str = ""
    logical_side: int | None = None
    value: int | None = None


def _active_massage(cycles: Mapping[str, str]) -> tuple[str, ...]:
    return tuple(key for key in ("mass_head_dt", "mass_foot_dt") if cycles.get(key, "00") != "00")


@dataclass(slots=True)
class _MassageSession:
    cycles: dict[str, str] = field(default_factory=dict)
    levels: ControllerState = field(default_factory=ControllerState)


@dataclass(frozen=True)
class PairedPanel:
    profile: SutaProfile
    cycles: Mapping[str, str]

    @cached_property
    def active_massage(self) -> tuple[str, ...]:
        # Read after the command takes a lane, then use the same zones on both links.
        return _active_massage(self.cycles)


_paired_panel_command: ContextVar[Mapping[str, PairedPanel] | None] = ContextVar(
    "suta_paired_panel", default=None,
)


@contextmanager
def paired_panel_scope(panels: Mapping[str, PairedPanel]) -> Generator[None]:
    token = _paired_panel_command.set(panels)
    try:
        yield
    finally:
        _paired_panel_command.reset(token)


def _is_text(packet: bytes) -> bool:
    """Whether an RBHC packet is (part of) a text reply. Angles always hold zero bytes."""
    return packet.isascii() and packet.decode().replace("\r\n", "").isprintable()


class SutaController(BedController):
    def __init__(
        self, coordinator: AdjustableBedCoordinator, *, name: str | None = None,
        variant: str | None = None,
    ) -> None:
        super().__init__(coordinator)
        # Display titles never override an explicit BLE identity. The saved
        # name is a legacy migration fallback, only for SUTA-prefixed names.
        stored = coordinator.entry.data.get(CONF_BLE_DEVICE_NAME)
        legacy = coordinator.entry.data.get("name", "")
        self.name = name if name is not None else stored if isinstance(stored, str) else legacy if isinstance(legacy, str) and legacy.startswith("SUTA-") else ""
        self.variant = variant
        self.current_app = variant == SUTA_VARIANT_32337
        self.paired_panel = self.current_app and coordinator.entry.data.get(CONF_SIDE) in PAIR_SIDES
        profile = profile_for_name(self.name, variant, paired=self.paired_panel)
        self.configured_profile = (
            profile if profile and (not self.paired_panel or can_use_pair_side(self.name)) else SHORT_NAME
        )
        self.family = "MOON" if self.profile.key == "IMattressFragment" else "TEMP" if self.profile.key == "TempControllerFragment" else "P1"
        self._link: Link | None = None
        self._receiver = TextReceiver()
        self.observations: dict[str, object] = {}
        # How many reports set each observation, so a write never hides a newer report.
        self._reports: Counter[str] = Counter()
        self._massage = (
            app_session(coordinator.hass, coordinator.address, ("suta", self.configured_profile.key), _MassageSession)
            if self.current_app else _MassageSession()
        )
        self._fan_settings: dict[str, int | str] = {}
        self._gesture_released = False
        self._gesture_context: CommandContext | None = None
        self._short_recall_pending = False
        self._cleanup_context = None
        self._heating_refresh: asyncio.Task[None] | None = None
        self._publish_massage_levels()

    @property
    def profile(self) -> SutaProfile:
        panel = self._active_panel()
        return panel.profile if panel else self.configured_profile

    def _active_panel(self) -> PairedPanel | None:
        if self.paired_panel and (panels := _paired_panel_command.get()):
            return panels.get(self._coordinator.address)
        return None

    def capture_paired_panel(self) -> PairedPanel:
        """Bind the panel and its session without sampling a queued command's zones."""
        return PairedPanel(self.configured_profile, self._massage.cycles)

    def command_capabilities_require_live(self, action: str) -> bool:
        if self.family == "MOON" and action.startswith("adaptive_"):
            return not action.endswith("_soft")
        command = self.configured_profile.commands.get(action)
        return not self.current_app and command is not None and command.kind == "lv"

    @property
    def command_capability_session(self) -> Link | None:
        return self._link

    @property
    def execution(self) -> ExecutionCapabilities:
        return self.profile.execution

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def control_characteristic_uuid(self) -> str:
        # No guessed FFF2 fallback. An empty offline role cannot be written.
        return self._link.write.uuid if self._link else ""

    @property
    def commands_share_timer(self) -> bool:
        return True

    def standard_button_hold_spec(self, key: str) -> ControllerHoldSpec | None:
        action = {"preset_tv": "both_set_tv", "preset_anti_snore": "both_set_snore",
                  "preset_zero_g": "set_mode_zerog"}.get(key)
        if key.startswith("preset_memory_"):
            action = "set_mode_both_m" + key.removeprefix("preset_memory_")
        return ControllerHoldSpec(action, release_button_key="suta_release") if action in self.held_control_options else None

    @property
    def supports_single_address_pairing(self) -> bool:
        # Controls already name their logical side. Whole-device heating and
        # queries must not be presented as side-isolated operations.
        return False

    @property
    def supports_motor_control(self) -> bool:
        return any(c.kind == "motion" for c in self.profile.commands.values())

    @property
    def supports_stop_all(self) -> bool:
        return "both_stop" in self.profile.commands

    @property
    def supports_memory_presets(self) -> bool:
        return self.memory_slot_count > 0

    @property
    def memory_slot_count(self) -> int:
        return max((n for n in range(1, 5) if f"mode_both_m{n}" in self.profile.commands), default=0)

    @property
    def supports_memory_programming(self) -> bool:
        return any(k.startswith("set_mode_both_m") for k in self.profile.commands)

    def is_memory_slot_programmable(self, memory_num: int) -> bool:
        return f"set_mode_both_m{memory_num}" in self.profile.commands

    def validate_memory_recall(self, memory_num: int) -> None:
        if f"mode_both_m{memory_num}" not in self.profile.commands:
            raise ValueError("This bed model has no such memory position")

    @property
    def supports_preset_flat(self) -> bool:
        return "mode_flat" in self.profile.commands

    @property
    def supports_preset_zero_g(self) -> bool:
        return "mode_zerog" in self.profile.commands

    @property
    def supports_preset_anti_snore(self) -> bool:
        return "both_snore" in self.profile.commands

    @property
    def supports_preset_tv(self) -> bool:
        return "both_tv" in self.profile.commands

    @property
    def supports_lights(self) -> bool:
        return "light_enable" in self.profile.commands

    @property
    def supports_discrete_light_control(self) -> bool:
        return self.supports_lights

    @property
    def light_state_is_assumed(self) -> bool:
        command = self.profile.commands.get("light_enable")
        return command is not None and command.kind == "light"

    @property
    def supports_position_feedback(self) -> bool:
        return self.profile.key == "MattressControllerMotorFragment"

    @property
    def reports_angles(self) -> bool:
        # RBHC notifications carry BACK and FOOT degrees; no other layout reports angles.
        return self.supports_position_feedback

    @property
    def position_number_specs(self) -> tuple[()]:
        # Raw RBHC feedback proves no target-angle command or seek calibration.
        return ()

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(
            k
            for k, c in self.profile.commands.items()
            if c.kind in ("motion", "save") and k != "reset_on"
        )

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.held_control_options or isinstance(duration_ms, bool) or not 1 <= duration_ms <= 60000:
            raise ValueError("Choose a control this bed offers and a duration of up to 60 seconds")

    def motor_pulse_settings(self) -> tuple[int, int]:
        return self._coordinator.motor_pulse_count, self.profile.refresh_ms or 150

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        # BOTT/TWO/HTWO remain app-labelled controls; they prove no anatomy.
        axes = (("back", "back"), ("legs", "foot"), ("head", "head"), ("lumbar", "tl"))
        names = (
            {"head": "head_end_tilt", "lumbar": "foot_end_tilt"}
            if self.profile.key in _TILTING_FRAMES
            else {}
        )
        return tuple(
            MotorControlSpec(
                axis, names.get(axis, axis), partial(_action, key="ctrl_" + remote + "_up"),
                partial(_action, key="ctrl_" + remote + "_down"), lambda c: c.stop_all(),
                scheduler_resource="*",
                hold=ControllerMotorHoldSpec("ctrl_" + remote + "_up", "ctrl_" + remote + "_down", press_is_native=True, stop_scope="side"),
            )
            for axis, remote in axes
            if all("ctrl_" + remote + "_" + direction in self.profile.commands for direction in ("up", "down"))
        )

    def _text_label(self, key: str, suffix: str) -> str | None:
        if self.current_app and key == "mode_m8":
            return "Position M8"
        if self.profile is YOGA_BED_PROFILE:
            if key == "mode_chair":
                return "Recliner"
            if key == "mode_both_pull":
                return "Stretch"
        if key in _STEP_ZONES:
            steps = self.profile.commands.get(key, SHARED.get(key))
            index = steps.suffixes.index(suffix) if steps is not None else 0
            return f"{_STEP_ZONES[key]} off" if index == 0 else f"{_STEP_ZONES[key]} {index}"
        if key in ("ctrl_two_up", "ctrl_two_down"):
            # TWO drives back and foot together; alone it is the panel's only motion.
            direction = "up" if key.endswith("_up") else "down"
            if (label := _TWO_LABELS.get(self.profile.key)) is None:
                both = all(f"ctrl_{axis}_up" in self.profile.commands for axis in ("back", "foot"))
                label = "Back and foot" if both else "Whole bed"
            return f"{label} {direction}"
        return _TEXT_LABELS.get(key)

    @staticmethod
    def _binary_label(key: str, payload: bytes) -> str:
        side = _SIDE_NAMES[payload[0]]
        if key in _BINARY_LABELS:
            return f"{side} {_BINARY_LABELS[key]}"
        if key.startswith("adaptive_"):
            _, mode, stiffness = key.split("_")
            return f"{side} adaptive mode {_ADAPTIVE_MODES.index(int(mode)) + 1}: {stiffness}"
        if key == "heating_timer":
            return f"{side} heating timer {payload[-1]} h"
        raise ValueError(f"No SUTA entity label for {key}")

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        result: list[ControllerButtonSpec | None] = []
        standard = {"mode_flat", "mode_zerog", "both_tv", "both_snore", "both_stop", "light_enable", "light_disable",
                    *(f"mode_both_m{i}" for i in range(1, 5)), *(f"set_mode_both_m{i}" for i in range(1, 5))}
        standard.update(control for spec in self.motor_control_specs if spec.hold is not None for control in (spec.hold.up_control, spec.hold.down_control))
        commands = self.commands
        for key, command in commands.items():
            if key in standard or key in _MASSAGE_STEPS.values() or key.startswith("fan_direction_"):
                continue
            for suffix in command.suffixes or ("",):
                label = self._text_label(key, suffix)
                if label is None:
                    continue
                spec = catalog_button(
                    "suta_" + key + suffix, label, partial(_action, key=key, suffix=suffix),
                    kind=Kind.SAVE if command.text.startswith("AT+SETMODE")
                    else Kind.PRESET if command.text.startswith("AT+MODE")
                    else Kind.MOTOR if command.kind == "motion" else None,
                    # The card confirms a save and sends it whole; hold_control still runs saves.
                    hold=ControllerHoldSpec(key, release_button_key="suta_release") if command.kind == "motion" else None,
                    requires_confirmation=command.kind == "save" or key == "reset_on",
                    enforce_confirmation=key == "reset_on",
                    enabled=key != "reset_on",
                    invalidates_position=command.kind in ("motion", "save") or command.text.startswith("AT+MODE"),
                )
                if spec is not None and key == "beep_enable":
                    # The app has no command that turns the beep off again.
                    spec = replace(spec, diagnostic=True)
                result.append(spec)
        for action in BINARY.values():
            if (
                self.family not in action.controllers
                or action.key in _BINARY_WITHOUT_BUTTON
                or action.key.startswith(("massage_strength_", "massage_timer_"))
            ):
                continue
            for prefix in action.prefixes:
                label = self._binary_label(action.key, prefix[6:])
                result.append(catalog_button(
                    "suta_" + action.key + "_" + prefix[6:].hex(), label,
                    partial(_binary_action, action=action.key, payload=prefix[6:]),
                    # Its payload names one half of this bed.
                    combine_sides=False,
                ))
        if self.supports_stop_all:
            # The card presses this when a held gesture ends.
            result.append(ControllerButtonSpec("suta_release", "Release held control", lambda c: c.stop_all(), release_only=True, translation_key="suta_release", card=CARD_HIDDEN))
        if not self.current_app and self.family == "P1" and {"both_snore", "mode_flat"} <= commands.keys():
            result.append(catalog_button("suta_snore_cycle", "Anti-snore then flat", partial(_action, key="snore_cycle"), kind=Kind.PRESET))
        if self.profile.stop_click:
            stops_massage = len(self.profile.stop_click) > 1
            result.append(ControllerButtonSpec(
                "suta_panel_stop",
                "Stop movement and massage" if stops_massage else "Stop movement",
                partial(_action, key="panel_stop"),
                translation_key="suta_panel_stop_massage" if stops_massage else "suta_panel_stop",
                stop_operation=True,
                scheduler_resource="*",
            ))
        if not self.current_app and "mass_head_dt" in commands and "mass_foot_dt" in commands:
            result.append(catalog_button("suta_massage_off", "Stop massage", partial(_action, key="massage_off")))
        return unique_buttons(result)

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        if self.family == "TEMP":
            return (
                ControllerSwitchSpec("suta_heating", "suta_heating", partial(_binary_switch, action="heating_power"),
                                     state_key=HEATING_ON, icon="mdi:radiator"),
                ControllerSwitchSpec("suta_heating_light", "suta_heating_light", partial(_binary_switch, action="heating_light"),
                                     state_key=HEATING_LIGHT_ON, icon="mdi:lightbulb"),
            )
        if self.family == "MOON":
            return tuple(
                ControllerSwitchSpec(f"suta_automatic_adjustment_{side}", f"suta_{_SIDE_NAMES[side].lower()}_automatic_adjustment",
                                     partial(_binary_switch, action="automatic_adjustment_switch", side=side),
                                     state_key=AUTOMATIC_ADJUSTMENT[side], icon="mdi:tune-variant")
                for side in (1, 2)
            )
        specs: list[ControllerSwitchSpec] = []
        if "angle_on" in self.commands and "angle_off" in self.commands:
            # The app's angle display on and off buttons; the bed reports no state.
            specs.append(ControllerSwitchSpec("suta_angle_reports", "suta_angle_reports", _angle_reports,
                                              icon="mdi:angle-acute"))
        if all(key in self.commands for key in _LOCK_COMMANDS):
            # The bed reports no lock state, so the switch shows the last command.
            scheduled_lock = self.current_app and self.profile.key in _CLICK_LOCK_PANELS
            specs.append(ControllerSwitchSpec(
                "suta_lock", "suta_lock", _lock, icon="mdi:lock",
                state_key=LOCKED if scheduled_lock else None,
                assumed_state=scheduled_lock,
            ))
        return tuple(specs)

    def controller_button_available(self, key: str) -> bool:
        for action in BINARY.values():
            prefix = "suta_" + action.key + "_"
            if key.startswith(prefix) and action.key.startswith("adaptive_") and not action.key.endswith("_soft"):
                payload = bytes.fromhex(key.removeprefix(prefix))
                return self.observations.get(f"side_{payload[0]}_adaptive") == int(action.key.split("_")[1])
        return True

    @property
    def massage_intensity_zones(self) -> list[str]:
        return [zone for zone, key in _MASSAGE_STEPS.items() if key in self.commands]

    @property
    def supports_massage_intensity_control(self) -> bool:
        return bool(self.massage_intensity_zones)

    @property
    def massage_intensity_max(self) -> int:
        return 3

    @property
    def auto_enable_massage(self) -> bool:
        # The app always shows its massage levels.
        return super().auto_enable_massage or bool(
            self.massage_intensity_zones or self._strength_sides
        )

    def massage_intensity_available(self, zone: str) -> bool:
        # A level is sent to the zones running, so it needs one running.
        return zone != "all" or bool(_active_massage(self._massage.cycles))

    async def set_massage_intensity(self, zone: str, level: int) -> None:
        key = _MASSAGE_STEPS.get(zone)
        command = self.commands.get(key) if key is not None else None
        if key is None or command is None or not 0 <= level < len(command.suffixes):
            raise ValueError("This bed model has no such massage level")
        # The command shows the level it sent.
        await self.action(key, command.suffixes[level])

    def _binary_sides(self, kind: str) -> tuple[int, ...]:
        """The sides a per-side setting (``massage_strength_``, ``massage_timer_``) exists for."""
        sides: set[int] = set()
        for action in BINARY.values():
            if self.family in action.controllers and action.key.startswith(kind):
                sides.update(prefix[6] for prefix in action.prefixes)
        return tuple(sorted(sides))

    @property
    def _strength_sides(self) -> tuple[int, ...]:
        """The sides whose massage strength the layout sets, 1-3 with no off."""
        return self._binary_sides("massage_strength_")

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        if self._has_fans:
            return (ControllerSelectSpec(
                "suta_fan_direction", "suta_fan_direction", _FAN_DIRECTION, ("up", "down"), _fan_direction,
            ),)
        if self.current_app and self.family == "TEMP":
            return tuple(
                ControllerSelectSpec(
                    key, key, HEATING_TIMER[side],
                    tuple(f"{hours} h" for hours in _HEATING_TIMERS),
                    partial(_heating_timer, side=side),
                )
                for side in (1, 2)
                for key in (f"suta_{_SIDE_NAMES[side].lower()}_heating_timer",)
            )
        # Each side's timer has its durations only: no command turns a timer off.
        return tuple(
            ControllerSelectSpec(
                f"suta_{_SIDE_NAMES[side].lower()}_massage_timer",
                f"massage_{_SIDE_NAMES[side].lower()}_timer",
                MASSAGE_TIMER[side],
                tuple(f"{minutes} min" for minutes in _MASSAGE_TIMERS),
                partial(_massage_timer, side=side),
                card=CARD_MASSAGE,
            )
            for side in self._binary_sides("massage_timer_")
        )

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        if self._has_fans:
            return tuple(
                ControllerNumberSpec(
                    f"suta_fan_{zone}_{field}", f"suta_fan_{zone}_{field}", state_key,
                    lower, upper, 1, partial(_fan_number, zone=zone, field=field), unit,
                    assumed_state=True,
                )
                for zone in _FAN_ZONES
                for field, state_key, lower, upper, unit in (
                    ("level", _FAN_LEVEL[zone], 0, 3, None),
                    ("timer", _FAN_TIMER[zone], 1, 120, "min"),
                )
            )
        if self.family != "TEMP":
            return tuple(
                ControllerNumberSpec(
                    f"suta_{_SIDE_NAMES[side].lower()}_massage_strength",
                    f"massage_{_SIDE_NAMES[side].lower()}_intensity",
                    MASSAGE_STRENGTH[side],
                    1,
                    3,
                    1,
                    partial(_massage_strength, side=side),
                    card=CARD_MASSAGE,
                )
                for side in self._strength_sides
            )
        return tuple(
            ControllerNumberSpec(f"suta_{side}_setpoint", f"suta_{side}_setpoint", state_key,
                                 22, 40, 1, partial(_setpoint, side=side), "°C")
            for side, state_key in ((1, LEFT_SETPOINT), (2, RIGHT_SETPOINT))
        )

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        if not self.current_app:
            return ()
        if self.supports_position_feedback:
            return feedback.RBHC_SENSORS
        return feedback.BINARY_SENSORS.get(self.family, ())

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        if not self.current_app or self.family != "TEMP":
            return ()
        key = feedback.WATER_LOW
        return (ControllerStateBinarySensorSpec(key, key, key, None,
                                                device_class=BinarySensorDeviceClass.PROBLEM),)

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return {"device_name": self.name, "layout": self.profile.key, "observations": dict(self.observations)}

    @property
    def commands(self) -> dict[str, Command]:
        if self.profile.key in ("short-name", "MattressControllerDrawerFragment"):
            return {}
        if self.current_app:
            return {**(CURRENT_SHARED if self.family == "P1" else {}), **self.profile.commands}
        return {**SHARED, **self.profile.commands}

    def _live(self, link: Link | None = None) -> Link:
        current = self._link
        if current is None or link is not None and current is not link or self._coordinator is not current.owner or self._coordinator.controller is not self or self.client is not current.client or not current.client.is_connected:
            raise ConnectionError("SUTA physical session changed")
        if self.command_side is not None:
            raise ValueError("SUTA controls require an explicit command's logical side")
        return current

    async def async_read_device_info(self, session: ControllerSession) -> bool:
        return True

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        if self._link is not None:
            self._notify_callback = callback
            return
        self.on_disconnect()
        self._notify_callback = callback
        client = self.client
        if client is None or not client.is_connected:
            raise ConnectionError("SUTA is disconnected")
        if self.profile.key in ("short-name", "MattressControllerDrawerFragment"):
            raise ValueError("Supply the complete supported SUTA Bluetooth name; drawer controls are excluded")
        service = client.services.get_service(service_for_name(self.name, self.variant))
        if service is None:
            raise ValueError("SUTA's name-selected GATT service is missing")
        write = None
        notifications = []
        for characteristic in service.characteristics:
            properties = set(characteristic.properties)
            if properties & {"write", "write-without-response"}:
                write = characteristic
            elif properties & {"notify", "indicate"}:
                notifications.append(characteristic)
        if write is None:
            raise ValueError("SUTA's selected service has no writable characteristic")
        response = not self.current_app or "write" in write.properties
        link = self._link = Link(client, write, tuple(notifications), self._coordinator, response)

        def receive(sender: BleakGATTCharacteristic, data: bytearray) -> None:
            try:
                self._live(link)
            except (ConnectionError, ValueError):
                return
            packet = bytes(data)
            self.forward_raw_notification(sender.uuid, packet, log_payload=not codec.private_notification(packet))
            if self.family == "MOON":
                state = moon(packet)
            elif self.family == "TEMP":
                state = temp(packet)
            elif self.name.startswith("SUTA-RBHC") and (self.current_app or not _is_text(packet)):
                state = {}
                if len(packet) >= 9:
                    back, extra1, foot, extra2 = struct.unpack(">hhhh", packet[1:9])
                    state = {"back": back, "foot": foot, "extra_1_raw": extra1, "extra_2_raw": extra2}
                    if self._notify_callback:
                        self._notify_callback("back", float(back))
                        self._notify_callback("legs", float(foot))
            else:
                state = self._receiver.feed(packet)
            if "displayed_setpoint" in state:
                # Heating was turned on. The acknowledgment names neither side's setpoint
                # (the app only resets the one it shows), so both are unknown until the
                # bed reports them again.
                for side in (1, 2):
                    self.observations.pop(f"side_{side}_setpoint", None)
                if self._heating_refresh is None or self._heating_refresh.done():
                    self._heating_refresh = self._coordinator.hass.async_create_task(
                        self._refresh_heating_state(link)
                    )
            self.observations.update(state)
            self._reports.update(state.keys())
            self._publish()
            if self.current_app:
                updates = tuple(feedback.updates(self.family, state))
                if updates:
                    self.forward_controller_state_updates(*updates)

        for characteristic in link.notifications:
            try:
                await client.start_notify(characteristic, receive)
            except BleakError:
                _LOGGER.warning("SUTA notification subscription failed on %s", characteristic.uuid)
            self._live(link)
        # Bleak's BlueZ helper negotiates MTU. MTU success is not an app gate.
        acquire = getattr(getattr(client, "_backend", None), "_acquire_mtu", None)
        if callable(acquire):
            try:
                result = acquire()
                if inspect.isawaitable(result):
                    await result
            except (AssertionError, BleakError, OSError, TimeoutError):
                pass
        self._live(link)
        self._publish()

    async def async_after_connect(self, session: ControllerSession) -> None:
        link = self._live()
        cancel = self._coordinator.cancel_command
        if self.family == "TEMP":
            for action in ("temperature_controller_state", "firmware_version"):
                if await pause(0.3, cancel):
                    return
                await self._send(link, codec.from_prefix(BINARY[action].prefixes[0]), cancel)
        elif self.family == "MOON":
            if await pause(0.3, cancel):
                return
            # The child pages' three jobs have unspecified relative order.
            # HA needs one observation per field, without duplicate page jobs.
            for action in ("current_mattress_state", "mattress_temperature", "firmware_version"):
                await self._send(link, codec.from_prefix(BINARY[action].prefixes[0]), cancel)
        elif self._has_fans:
            direction = self._fan_settings.get("direction", "down")
            bursts = [(self.commands[f"fan_direction_{direction}"], "")]
            for zone in _FAN_ZONES:
                if (level := self._fan_settings.get(f"{zone}_level")) is not None:
                    bursts.extend(self._fan_zone_bursts(zone, str(level)))
            await self._schedule_bursts(link, cancel, *bursts)

    async def _refresh_heating_state(self, link: Link) -> None:
        """Ask for the full state, as the app does when it shows a side."""
        asked = False

        def written() -> None:
            nonlocal asked
            asked = True

        async def send(controller: BedController) -> None:
            # Only on the link that acknowledged; a later link reads state on connect.
            if controller is self and self._link is link:
                query = BINARY["temperature_controller_state"].prefixes[0]
                await self._send(
                    link, codec.from_prefix(query), self._coordinator.cancel_command, on_written=written
                )

        while self._link is link:
            try:
                # An inspection never preempts a running or queued command.
                await self._coordinator.async_execute_controller_command(
                    send, kind=CommandKind.INSPECTION, read_positions_after_operation=False
                )
            except Exception as err:  # noqa: BLE001 - the setpoints stay unknown
                _LOGGER.debug("SUTA heating state was not refreshed: %s", err)
                return
            if asked:
                return
            await asyncio.sleep(1)  # Stop or a newer command dropped the question.

    def on_disconnect(self) -> None:
        self._link = None
        self._receiver = TextReceiver()
        self.observations.clear()
        self._gesture_released = False
        self._gesture_context = None
        self._short_recall_pending = False
        if self.current_app:
            self._cleanup_context = None
            settings = (
                tuple(HEATING_TIMER.values()) if self.family == "TEMP"
                else (LOCKED,) if self.profile.key in _CLICK_LOCK_PANELS else ()
            )
            self.forward_controller_state_updates(
                *(key(None) for key in settings),
                *(StateUpdate(key, None) for spec in (
                    *self.controller_state_sensor_specs, *self.controller_state_binary_sensor_specs,
                ) for key in (spec.state_key, *spec.attribute_keys)),
            )
        else:
            self._massage.cycles.clear()
        self._publish()
        if not self.current_app:
            self._publish_massage_levels()

    def _publish_massage_levels(self) -> None:
        keys = (massage_intensity(zone) for zone in self.massage_intensity_zones)
        self.forward_controller_state_updates(
            *(key(self._massage.levels.get(key)) for key in keys)
        )

    def _sent_massage(self, *updates: StateUpdate) -> AbstractContextManager[None]:
        if not self.current_app or not updates:
            return self.sent_state(*updates)

        def show(delivery: Delivery) -> None:
            if delivery is Delivery.NONE:
                return
            shown = updates if delivery is Delivery.SENT else tuple(StateUpdate(update.key, None) for update in updates)
            self._massage.levels.update((update.key, update.value) for update in shown)
            self.forward_controller_state_updates(*shown)

        return delivered(show)

    async def stop_notify(self) -> None:
        link = self._link
        self.on_disconnect()
        if link is not None and link.client.is_connected:
            for characteristic in link.notifications:
                await link.client.stop_notify(characteristic)

    def _publish(self) -> None:
        left, right = self.observations.get("side_1_setpoint"), self.observations.get("side_2_setpoint")
        power, light = self.observations.get("power"), self.observations.get("light")
        automatic = {side: self.observations.get(f"side_{side}_automatic_checked") for side in (1, 2)}
        self.forward_controller_state_updates(
            LEFT_SETPOINT(left if isinstance(left, int) else None),
            RIGHT_SETPOINT(right if isinstance(right, int) else None),
            HEATING_ON(self._heating_flag(power)),
            HEATING_LIGHT_ON(self._heating_flag(light)),
            *(
                HEATING_TIMER[side](f"{value} h" if value in _HEATING_TIMERS else None)
                for side in (1, 2)
                for value in (self.observations.get(f"side_{side}_timer"),)
                if self.current_app and self.family == "TEMP"
            ),
            *(AUTOMATIC_ADJUSTMENT[side](value if isinstance(value, bool) else None) for side, value in automatic.items()),
            *(
                MASSAGE_STRENGTH[side](value if isinstance(value, int) and value in (1, 2, 3) else None)
                for side in (1, 2)
                for value in (self.observations.get(f"side_{side}_strength"),)
            ),
            # TEMP reports its heating timers under the same names.
            *(
                MASSAGE_TIMER[side](f"{value} min" if value in _MASSAGE_TIMERS else None)
                for side in (1, 2)
                for value in (self.observations.get(f"side_{side}_timer"),)
                if self.family == "MOON"
            ),
        )

    def _heating_flag(self, value: object) -> bool | None:
        if isinstance(value, int) and (self.current_app or value in (0, 1)):
            return value != 0
        return None

    @property
    def _has_fans(self) -> bool:
        return "fan_stop" in self.profile.commands

    @property
    def persisted_app_state_key(self) -> str | None:
        return _FAN_SLOT if self._has_fans else None

    @property
    def persisted_app_state(self) -> Mapping[str, Any] | None:
        return self._fan_settings if self._has_fans else None

    @property
    def retain_live_controller_offline(self) -> bool:
        return self._has_fans

    def restore_persisted_app_state(self, state: Mapping[str, Any]) -> None:
        if not self._has_fans:
            return
        self._fan_settings = {}
        if state.get("direction") in ("up", "down"):
            self._fan_settings["direction"] = state["direction"]
        for zone in _FAN_ZONES:
            for setting, allowed in (("level", range(4)), ("timer", range(1, 121))):
                key = f"{zone}_{setting}"
                value = state.get(key)
                if type(value) is int and value in allowed:
                    self._fan_settings[key] = value
        self._publish_fans()

    def _timer_minutes(self, zone: str) -> int:
        return int(self._fan_settings.get(f"{zone}_timer", 120))

    def _publish_fans(self) -> None:
        direction = str(self._fan_settings.get("direction", "down"))
        self.forward_controller_state_updates(
            _FAN_DIRECTION(direction),
            *(_FAN_LEVEL[zone](int(self._fan_settings.get(f"{zone}_level", 0))) for zone in _FAN_ZONES),
            *(_FAN_TIMER[zone](self._timer_minutes(zone)) for zone in _FAN_ZONES),
        )
        # A completed write can publish just after its Bluetooth link drops.
        self._coordinator.save_app_state(self)

    def _fan_zone_bursts(self, zone: str, level: str) -> tuple[tuple[Command, str], ...]:
        return (
            (self.commands[f"fan_{zone}_level"], level),
            (self.commands[f"fan_{zone}_timer"], codec.fan_timer(self._timer_minutes(zone))),
        )

    async def _set_fan(self, link: Link, cancel: asyncio.Event, request: Request) -> None:
        command = self.commands[request.action]
        if request.action == "fan_stop":
            stopped = False

            def mark_stopped(_text: str) -> None:
                nonlocal stopped
                if stopped:
                    return
                stopped = True
                for zone in _FAN_ZONES:
                    self._fan_settings.pop(f"{zone}_level", None)
                self._fan_settings.pop("direction", None)
                self._publish_fans()

            await self._schedule_bursts(
                link, cancel, (command, ""), on_written=mark_stopped,
            )
            return

        value: int | str
        if request.action.startswith("fan_direction_"):
            key, value = "direction", request.action.removeprefix("fan_direction_")
            bursts = ((command, ""),)
        else:
            _, zone, field = request.action.split("_")
            key = f"{zone}_{field}"
            value = int(request.suffix)
            if field == "timer":
                if not cancel.is_set():
                    self._fan_settings[key] = value
                    self._publish_fans()
                return
            bursts = self._fan_zone_bursts(zone, request.suffix)

        def mark_setting(text: str) -> None:
            # The paired timer burst is independent of the level it accompanies.
            if text == command.text + request.suffix and self._fan_settings.get(key) != value:
                self._fan_settings[key] = value
                self._publish_fans()

        await self._schedule_bursts(link, cancel, *bursts, on_written=mark_setting)

    async def _send(
        self,
        link: Link,
        packet: bytes,
        cancel: asyncio.Event,
        *,
        deadline: float | None = None,
        on_written: Callable[[], None] | None = None,
    ) -> float | None:
        """Settle a submitted write, with no retry FIFO or stale refresh backfill."""
        stamp: float | None = None

        async def write() -> None:
            nonlocal stamp
            async with self._ble_lock:
                self._live(link)
                if cancel.is_set() or deadline is not None and monotonic() >= deadline:
                    note_frame_skipped()
                    return
                admit_frame(cancel)
                stamp = monotonic()
                self._record_command_trace(link.write.uuid, packet, response=link.response, characteristic=link.write)
                async with asyncio.timeout(WRITE_TIMEOUT):
                    await link.client.write_gatt_char(link.write, packet, response=link.response)
                    note_frame_written(cancel)
                    if on_written is not None:
                        on_written()

        await settled(write())
        return stamp

    async def _schedule(self, link: Link, command: Command, suffix: str, cancel: asyncio.Event) -> None:
        if self.current_app:
            await self._schedule_bursts(link, cancel, (command, suffix))
            return
        for index in range(command.count):
            delay = command.delay_ms if index == 0 else command.interval_ms
            if delay and await pause(delay / 1000, cancel):
                return
            await self._send(link, codec.text(command.text + suffix), cancel)

    async def _schedule_bursts(
        self, link: Link, cancel: asyncio.Event, *bursts: tuple[Command, str],
        on_written: Callable[[str], None] | None = None,
        deadline: float | None = None,
        started_at: float | None = None,
    ) -> None:
        """Merge independent enqueue deadlines into the physical link's write lane."""
        due = sorted(
            (command.delay_ms + index * command.interval_ms, order, command.text + suffix)
            for order, (command, suffix) in enumerate(bursts)
            for index in range(command.count)
        )
        started = monotonic() if started_at is None else started_at
        first_error: BleakError | TimeoutError | None = None
        written = 0

        def record(command_text: str) -> None:
            nonlocal written
            written += 1
            if on_written is not None:
                on_written(command_text)

        try:
            for offset, _, command_text in due:
                scheduled = started + offset / 1000
                if deadline is not None and scheduled >= deadline:
                    break
                if await pause(max(0, scheduled - monotonic()), cancel):
                    break
                try:
                    if await self._send(
                        link, codec.text(command_text), cancel, deadline=deadline,
                        on_written=partial(record, command_text),
                    ) is None:
                        break
                except (BleakError, TimeoutError) as err:
                    if first_error is None:
                        first_error = err
            if first_error is not None:
                raise first_error
        finally:
            if written < len(due):
                note_frame_skipped()

    async def _schedule_light(self, link: Link, command: Command, cancel: asyncio.Event) -> None:
        """Follow the app's submission schedule on one serialized BLE link."""
        packet = codec.text(command.text)
        due = monotonic() + command.delay_ms / 1000
        first_error: BleakError | TimeoutError | None = None
        written = 0

        def mark_written() -> None:
            nonlocal written
            written += 1

        try:
            for _ in range(command.count):
                delay = due - monotonic()
                if cancel.is_set() or (delay > 0 and await pause(delay, cancel)):
                    break
                try:
                    await self._send(link, packet, cancel, on_written=mark_written)
                except (BleakError, TimeoutError) as err:
                    # The app's empty callback leaves the next submission due.
                    if first_error is None:
                        first_error = err
                due += command.interval_ms / 1000
            if first_error is not None:
                raise first_error
        finally:
            if written < command.count:
                note_frame_skipped()

    async def _release(self, link: Link) -> None:
        stop_command = self.profile.commands.get("both_stop")
        if stop_command is None or self._link is not link:
            return

        command = stop_command
        started = monotonic()

        async def stop(index: int) -> None:
            if self.current_app:
                delay = started + (command.delay_ms + index * command.interval_ms) / 1000 - monotonic()
                if delay > 0:
                    await asyncio.sleep(delay)
            else:
                await asyncio.sleep((command.interval_ms if index else command.delay_ms) / 1000)
            await self._send(link, codec.text(command.text), asyncio.Event())

        async def release() -> None:
            await attempt_all(partial(stop, index) for index in range(command.count))
            if (context := current_command_context()) is not None:
                context.cleanup_stop_sent = True
                if self.current_app:
                    # Receiver-wide callbacks decide whether motor release is
                    # enough. stop_all reuses it, while panel STOP can do more.
                    context.cleanup_covers_motor = lambda resource: resource != "*"
                self._cleanup_context = context

        await settled(release())

    def on_gesture_release(self) -> bool | None:
        if not self.current_app:
            self._gesture_released = True
            return None
        context = self._gesture_context
        if context is None or not context.active:
            return None
        if context.lease is not None:
            return True  # Let the scheduler retire the matching lease.
        if self._short_recall_pending:
            return False  # The tap has already been resolved to a recall.
        # The release button ends this finite gesture in its own lane. Using
        # the generic STOP path here would cancel its short recall as well.
        if not context.cancel_event.is_set():
            context.request_cancel(CommandOutcome.RELEASED)
        return False

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        self._gesture_context = current_command_context() if self.current_app else None
        try:
            await self._run_control(control, duration_ms)
        finally:
            self._gesture_context = None

    async def _run_control(self, control: str, duration_ms: int | None) -> None:
        """Run a finite gesture, or a dedicated save's complete bounded burst."""
        command = self.profile.commands[control]
        link, cancel = self._live(), self._coordinator.cancel_command
        self._gesture_released = False
        if command.kind == "motion":
            assert duration_ms is not None
            duration_ms = self.leased_hold_ms(duration_ms)
            try:
                if self.current_app:
                    started = monotonic()
                    deadline = started + duration_ms / 1000
                    offsets = (
                        range(command.delay_ms + index * command.interval_ms, duration_ms, self.profile.refresh_ms)
                        for index in range(command.count)
                    )
                    for offset, following in pairwise(chain(merge(*offsets), (duration_ms,))):
                        if await pause(max(0, started + offset / 1000 - monotonic()), cancel):
                            break
                        if monotonic() >= started + following / 1000:
                            continue
                        if await self._send(link, codec.text(command.text), cancel, deadline=deadline) is None:
                            break
                    if (remaining := deadline - monotonic()) > 0:
                        await pause(remaining, cancel)
                    return
                stamp = await self._send(link, codec.text(command.text), cancel)
                if stamp is None:
                    return
                deadline = stamp + duration_ms / 1000
                for _ in range(999):
                    remaining = deadline - monotonic()
                    if remaining <= 0 or await pause(min(self.profile.refresh_ms / 1000, remaining), cancel):
                        break
                    if await self._send(link, codec.text(command.text), cancel, deadline=deadline) is None:
                        break
            finally:
                await self._release(link)
            return
        threshold = self.profile.threshold_s
        started = monotonic()
        programmed = False
        try:
            cancelled = await pause(threshold if duration_ms is None else min(duration_ms / 1000, threshold), cancel)
            if not cancelled and (duration_ms is None or duration_ms >= threshold * 1000) and monotonic() - started >= threshold:
                programmed = True
                if self.current_app:
                    bursts = ((command, ""),)
                    if command.count == 6:
                        first = replace(command, count=3)
                        second = replace(first, delay_ms=first.delay_ms + 200)
                        bursts = ((first, ""), (second, ""))
                    deadline = None if duration_ms is None else started + duration_ms / 1000
                    await self._schedule_bursts(
                        link, cancel, *bursts,
                        deadline=deadline, started_at=started + threshold if deadline is not None else None,
                    )
                elif duration_ms is None:
                    # The finite packet count and per-write timeout bound this
                    # explicit save. Radio latency must not turn it into a tap.
                    await self._schedule(link, command, "", cancel)
                else:
                    deadline = started + duration_ms / 1000
                    for index in range(command.count):
                        delay = command.delay_ms if index == 0 else command.interval_ms
                        if delay and await pause(min(delay / 1000, max(0, deadline - monotonic())), cancel):
                            break
                        if monotonic() > deadline or index and monotonic() >= deadline:
                            break
                        await self._send(link, codec.text(command.text), cancel, deadline=deadline if delay else None)
            elif duration_ms is not None and (recall := self._recall_for(command)) is not None:
                self._short_recall_pending = self.current_app
                if cancelled or (self.current_app and cancel.is_set()):
                    await self._recall_on_release(link, recall)
                else:
                    await self._schedule(link, recall, "", cancel)
        except asyncio.CancelledError:
            if not self.current_app and duration_ms is not None and not programmed and self._gesture_released and self._link is link:
                recall = self._recall_for(command)
                if recall is not None:
                    await self._schedule(link, recall, "", asyncio.Event())
            raise
        finally:
            self._short_recall_pending = False
            if self.profile.key == "MattressControllerES204Fragment":
                await self._release(link)

    async def _recall_on_release(self, link: Link, recall: Command) -> None:
        if not self.current_app:
            if self._gesture_released:
                await self._schedule(link, recall, "", asyncio.Event())
            return
        context = current_command_context()
        if context is not None and context.cancel_reason is CommandOutcome.RELEASED:
            with command_frames_counted():
                await self._schedule(link, recall, "", context.cancel_event_after(context.cancel_generation))

    def _recall_for(self, command: Command) -> Command | None:
        text = command.text.replace("AT+SETMODE=", "AT+MODE=", 1)
        return next((c for c in self.profile.commands.values() if c.text == text and c.kind != "save"), None)

    def validate_request(self, request: Request, *, live: bool = True) -> None:
        if request.action not in BINARY and (request.logical_side is not None or request.value is not None):
            raise ValueError("This command has no side or value. Leave them out")
        if request.action == "panel_stop":
            if not self.profile.stop_click or request.suffix:
                raise ValueError("This bed model does not offer that stop action")
            return
        if request.action == "delete_alarm":
            if not self.current_app or self.family != "P1" or not _DELETE_ALARM.fullmatch(request.suffix):
                raise ValueError("Choose a weekday (Sunday 0) and a four-digit alarm time")
            return
        if request.action in ("snore_cycle", "massage_off") and request.suffix:
            raise ValueError("This action takes no value. Leave it out")
        if request.action in ("snore_cycle", "massage_off"):
            required = () if request.action == "snore_cycle" else ("mass_head_dt", "mass_foot_dt")
            if self.current_app or not self.commands or self.family != "P1" or not all(key in self.profile.commands for key in required):
                raise ValueError("This bed model does not offer that action")
            return
        if request.action in BINARY and self.family in BINARY[request.action].controllers:
            prefix = self._binary_prefix(request)
            if live and request.action.startswith("adaptive_") and not request.action.endswith("_soft"):
                current = self.observations.get(f"side_{request.logical_side}_adaptive")
                if current not in (4, 5, 6, 7, 14) or current != prefix[3]:
                    raise ValueError("Wait until the bed reports its adaptive mode, then change the firmness")
            return
        command = self.commands.get(request.action)
        if command is None:
            raise ValueError("This bed model does not offer that command")
        clock_suffix = command.kind == "clock" and len(request.suffix) == 10 and request.suffix.isdecimal()
        if command.suffixes and request.suffix not in command.suffixes or not command.suffixes and request.suffix and not clock_suffix:
            raise ValueError("Choose a value this command offers")
        if request.logical_side is not None or request.value is not None:
            raise ValueError("This command has no side or value. Leave them out")
        if live and command.kind == "lv" and not self.current_app:
            if not _active_massage(self._massage.cycles):
                raise ValueError("Enable that massage zone before choosing its level")

    def _binary_prefix(self, request: Request) -> bytes:
        action = BINARY[request.action]
        options = action.prefixes
        if request.suffix:
            raise ValueError("Binary SUTA controls do not accept text suffixes")
        side_owned = len(options[0][6:]) == 2
        if side_owned:
            if request.logical_side not in (1, 2):
                raise ValueError("Select logical side 1 or 2 for this SUTA control")
            options = tuple(p for p in options if p[6] == request.logical_side)
        elif request.logical_side is not None:
            raise ValueError("This SUTA control applies to the complete device")
        if request.value is not None:
            options = tuple(p for p in options if p[-1] == request.value)
        if len(options) != 1:
            raise ValueError("Choose a value this action offers")
        return options[0]

    async def execute_request(self, request: Request) -> None:
        self.validate_request(request)
        link, cancel = self._live(), self._coordinator.cancel_command
        if self.current_app and request.action == "both_stop":
            await self.stop_all()
            return
        if self.profile.key in _CLICK_LOCK_PANELS and self.current_app and request.action in _LOCK_COMMANDS:
            with self.sent_state(LOCKED(request.action == "set_lock_on"), is_current=lambda: self._link is link):
                await self._schedule(link, self.commands[request.action], "", cancel)
            return
        if request.action == "delete_alarm":
            command = codec.alarm_command("DA", int(request.suffix[0]), request.suffix[1:], "01")
            await self._schedule(link, replace(CURRENT_SHARED["get_alarm"], text=command), "", cancel)
            await self._schedule(link, self.commands["get_alarm"], "", cancel)
            return
        if request.action.startswith("fan_"):
            await self._set_fan(link, cancel, request)
            return
        if request.action == "panel_stop":
            stop_cycles = {
                command.text + "00": key for key in ("mass_head_dt", "mass_foot_dt")
                if (command := self.commands.get(key)) is not None
            } if len(self.profile.stop_click) > 1 else {}

            def stop_zone(text: str) -> None:
                if (key := stop_cycles.get(text)) is not None:
                    self._massage.cycles[key] = "00"

            steps = tuple(update for key in stop_cycles.values() for update in self._massage_step(key, "00"))
            with self._sent_massage(*steps):
                await self._schedule_bursts(
                    link, cancel, *((command, "") for command in self.profile.stop_click),
                    on_written=stop_zone,
                )
            return
        if request.action in BINARY and self.family in BINARY[request.action].controllers:
            side = request.logical_side
            # The resolved payload's last byte is the value sent, also when the request names none.
            prefix = self._binary_prefix(request)
            if request.action == "automatic_adjustment_switch":
                field = f"side_{side}_automatic_checked"
                reports = self._reports[field]
                sent = await self._send(link, codec.from_prefix(prefix), cancel)
                if sent is not None and self._link is link and self._reports[field] == reports:
                    self.observations[field] = prefix[-1] == 1
                    self._publish()
                return
            shown = next(
                (
                    field
                    for kind, field in (("massage_strength_", "strength"), ("massage_timer_", "timer"))
                    if request.action.startswith(kind)
                ),
                None,
            )

            field = f"side_{side}_{shown}"
            reports = self._reports[field]

            def show(delivery: Delivery) -> None:
                # A strength or timer shows as far as its write reached this link's bed, also
                # when cancelled after it, until the bed's next full-state report replaces it.
                # A report that arrived while the write went out is newer than the write.
                if (
                    shown is None
                    or side not in (1, 2)
                    or self._link is not link
                    or delivery is Delivery.NONE
                    or self._reports[field] != reports
                ):
                    return
                self.observations[field] = (
                    prefix[-1] if delivery is Delivery.SENT else None
                )
                self._publish()

            with delivered(show):
                await self._send(link, codec.from_prefix(prefix), cancel)
            return
        if request.action == "snore_cycle":
            # Direct BLE consequence of the excluded phone detector. This
            # admitted HA operation owns both halves and never reconnects later.
            await self._schedule(link, SNORE_EFFECT, "", cancel)
            if not await pause(60, cancel):
                await self._schedule(link, FLAT_EFFECT, "", cancel)
            return
        if request.action == "massage_off":
            started = monotonic()
            for offset, key, suffix in ((0.1, "both_stop", ""), (0.4, "mass_head_dt", "00"), (0.7, "mass_foot_dt", "00")):
                if await pause(max(0, started + offset - monotonic()), cancel):
                    return
                # The zone's level shows as off, as far as the stop reached the bed.
                with self.sent_state(*self._massage_step(key, suffix)):
                    await self._send(link, codec.text(self.commands[key].text + suffix), cancel)
                    if suffix:
                        self._massage.cycles[key] = suffix
            return
        command = self.commands[request.action]
        if command.kind == "lv":
            panel = self._active_panel()
            zones = panel.active_massage if panel else _active_massage(self._massage.cycles)
            if self.current_app:
                if not zones:
                    return
                with self._sent_massage(*self._massage_step(request.action, request.suffix)):
                    await self._schedule_bursts(
                        link, cancel,
                        *((replace(level, delay_ms=level.delay_ms + 200 * index), request.suffix)
                          for index, zone in enumerate(zones)
                          for level in (self.commands[zone.replace("_dt", "_lv")],)),
                    )
                return
            started = monotonic()
            with self.sent_state(*self._massage_step(request.action, request.suffix)):
                for index, zone in enumerate(zones):
                    if await pause(max(0, started + (0.1 if index == 0 else 0.3) - monotonic()), cancel):
                        # The zones not reached keep their old level: only partly sent.
                        note_frame_skipped()
                        return
                    level = self.commands[zone.replace("_dt", "_lv")]
                    await self._send(link, codec.text(level.text + request.suffix), cancel)
            return
        if command.kind == "motion":
            refresh_ms = self.profile.refresh_ms
            duration = self._coordinator.motor_pulse_count * refresh_ms
            if self.current_app and command.delay_ms >= duration:
                # U600's first frame is delayed. Give a tap one full refresh window
                # when its ordinary deadline precedes the first submission.
                duration = command.delay_ms + refresh_ms
            await self.hold_control(request.action, duration)
        elif command.kind == "save":
            await self._run_control(request.action, None)
        elif command.kind == "light":
            with self.sent_state(
                UNDER_BED_LIGHTS_ON(request.action == "light_enable"),
                is_current=lambda: self._link is link,
            ):
                await self._schedule_light(link, command, cancel)
        else:
            suffix = (request.suffix or dt_util.now().strftime("%y%m%d%H%M")) if command.kind == "clock" else request.suffix
            # A massage step shows as its zone's level, as far as it reached the bed.
            step = self._massage_step(request.action, suffix)
            with self._sent_massage(*step):
                if self.current_app and command.kind == "dt":
                    def mark_duty(_text: str) -> None:
                        self._massage.cycles[request.action] = suffix

                    await self._schedule_bursts(
                        link, cancel, (command, suffix),
                        on_written=mark_duty,
                    )
                    return
                await self._schedule(link, command, suffix, cancel)
                stepped = command.kind in ("dt", "lv", "fan") and not cancel.is_set()
                if stepped:
                    self._massage.cycles[request.action] = suffix
            if stepped and not step:
                self._publish()

    def _massage_step(self, key: str, suffix: str) -> tuple[StateUpdate, ...]:
        """A massage step command's level, as its zone's massage level."""
        zone = next((zone for zone, step in _MASSAGE_STEPS.items() if step == key), None)
        if zone is None:
            return ()
        step = (massage_intensity(zone)(self.commands[key].suffixes.index(suffix)),)
        if zone != "all" and suffix != "00" and _MASSAGE_STEPS["all"] in self.commands:
            # Starting a zone puts the strength the app shows for both back to 00.
            step += (massage_intensity("all")(0),)
        return step

    @property
    def supports_clock_sync(self) -> bool:
        return CLOCK_COMMAND in self.commands

    async def sync_clock(self) -> None:
        # An empty suffix makes the clock command send Home Assistant's local time.
        if not self.current_app:
            await self.execute_request(Request(CLOCK_COMMAND))
            return
        if not self.supports_clock_sync:
            await super().sync_clock()
            return
        link, cancel = self._live(), self._coordinator.cancel_command
        await self._schedule_bursts(
            link, cancel,
            (self.commands[CLOCK_COMMAND], dt_util.now().strftime("%y%m%d%H%M")),
            (replace(self.commands["get_date"], delay_ms=1200), ""),
            (replace(self.commands["get_alarm"], delay_ms=2200), ""),
        )

    @property
    def alarm_capability(self) -> AlarmCapability | None:
        # Text layouts keep one alarm per weekday and time; the app lists them with get_alarm.
        if self.family != "P1" or "get_alarm" not in self.commands:
            return None
        return AlarmCapability(weekdays=True, time_to_turn_off=True)

    def _alarm_texts(self, alarm: AlarmRequest) -> tuple[str, ...]:
        """One frame per weekday, Sunday 0. The app's Loop switch repeats the days weekly."""
        if alarm.weekdays:
            days, loop = sorted((day + 1) % 7 for day in alarm.weekdays), "01"
        else:
            days, loop = [(alarm.occurrence().weekday() + 1) % 7], "00"
        # The app turns an alarm off (CA) with the same day, time and loop it set (SA).
        operation = "SA" if alarm.enabled else "CA"
        return tuple(codec.alarm_command(operation, day, f"{alarm.hour:02d}{alarm.minute:02d}", loop) for day in days)

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        link, cancel = self._live(), self._coordinator.cancel_command
        for index, text in enumerate(self._alarm_texts(alarm)):
            if index and await pause(1, cancel):
                return
            delay = 200 if self.current_app else 100
            await self._schedule(link, Command(text, "tap", 3, delay, delay, (), "VM"), "", cancel)
        await self._schedule(link, self.commands["get_alarm"], "", cancel)

    async def write_command(self, command: bytes, repeat_count: int = 1, repeat_delay_ms: int = 100, cancel_event: asyncio.Event | None = None) -> None:
        link = self._live()
        cancel = self._coordinator.cancel_command if cancel_event is None else cancel_event
        for index in range(repeat_count):
            if index and await pause(repeat_delay_ms / 1000, cancel):
                break
            await self._send(link, command, cancel)

    async def action(self, key: str, suffix: str = "") -> None:
        await self.execute_request(Request(key, suffix))

    async def stop_all(self) -> None:
        if CONTROLLER_GESTURE_RELEASE.get():
            return
        if (context := current_command_context()) is not None:
            for preempted in context.preempted_contexts:
                if preempted.cleanup_stop_sent and preempted is self._cleanup_context:
                    preempted.cleanup_stop_sent = False
                    self._cleanup_context = None
                    return
        await self._release(self._live())

    move_head_stop = move_back_stop = move_legs_stop = move_feet_stop = move_lumbar_stop = stop_all

    async def move_back_up(self) -> None:
        await self.action("ctrl_back_up")

    async def move_back_down(self) -> None:
        await self.action("ctrl_back_down")

    async def move_legs_up(self) -> None:
        await self.action("ctrl_foot_up")

    async def move_legs_down(self) -> None:
        await self.action("ctrl_foot_down")

    async def move_head_up(self) -> None:
        await self.action("ctrl_head_up")

    async def move_head_down(self) -> None:
        await self.action("ctrl_head_down")

    async def move_lumbar_up(self) -> None:
        await self.action("ctrl_tl_up")

    async def move_lumbar_down(self) -> None:
        await self.action("ctrl_tl_down")

    move_feet_up = move_legs_up
    move_feet_down = move_legs_down

    async def preset_flat(self) -> None:
        await self.action("mode_flat")

    async def preset_zero_g(self) -> None:
        await self.action("mode_zerog")

    async def preset_anti_snore(self) -> None:
        await self.action("both_snore")

    async def preset_tv(self) -> None:
        await self.action("both_tv")

    async def preset_memory(self, memory_num: int) -> None:
        self.validate_memory_recall(memory_num)
        await self.action(f"mode_both_m{memory_num}")

    async def program_memory(self, memory_num: int) -> None:
        if not self.is_memory_slot_programmable(memory_num):
            raise ValueError("This bed model cannot save that memory position")
        await self.action(f"set_mode_both_m{memory_num}")

    async def lights_on(self) -> None:
        await self.action("light_enable")

    async def lights_off(self) -> None:
        await self.action("light_disable")


async def _action(controller: BedController, key: str, suffix: str = "") -> None:
    if not isinstance(controller, SutaController):
        raise ValueError("SUTA controller required")
    await controller.action(key, suffix)


async def _fan_direction(controller: BedController, option: str) -> None:
    await _action(controller, f"fan_direction_{option}")


async def _fan_number(controller: BedController, value: float, *, zone: str, field: str) -> None:
    if not float(value).is_integer():
        raise ValueError("Choose a whole number")
    suffix = codec.fan_timer(int(value)) if field == "timer" else str(int(value))
    await _action(controller, f"fan_{zone}_{field}", suffix)


async def _binary_action(controller: BedController, action: str, payload: bytes) -> None:
    if not isinstance(controller, SutaController):
        raise ValueError("SUTA controller required")
    await controller.execute_request(Request(action, logical_side=payload[0] if len(payload) == 2 else None, value=payload[-1]))


async def _massage_timer(controller: BedController, option: str, *, side: int) -> None:
    minutes = int(option.removesuffix(" min"))
    await _binary_action(controller, f"massage_timer_{minutes}", bytes((side, minutes)))


async def _heating_timer(controller: BedController, option: str, *, side: int) -> None:
    await _binary_action(controller, "heating_timer", bytes((side, int(option.removesuffix(" h")))))


async def _massage_strength(controller: BedController, value: float, *, side: int) -> None:
    if not isinstance(controller, SutaController):
        raise ValueError("SUTA controller required")
    level = int(value)
    await controller.execute_request(
        Request(f"massage_strength_{level}", logical_side=side, value=level)
    )


async def _binary_switch(controller: BedController, enabled: bool, *, action: str, side: int | None = None) -> None:
    if not isinstance(controller, SutaController):
        raise ValueError("SUTA controller required")
    await controller.execute_request(Request(action, logical_side=side, value=int(enabled)))


async def _angle_reports(controller: BedController, enabled: bool) -> None:
    await _action(controller, "angle_on" if enabled else "angle_off")


async def _lock(controller: BedController, enabled: bool) -> None:
    await _action(controller, "set_lock_on" if enabled else "set_lock_off")


async def _setpoint(controller: BedController, value: float, *, side: int) -> None:
    if not isinstance(controller, SutaController) or not float(value).is_integer():
        raise ValueError("Choose an integral SUTA temperature")
    await controller.execute_request(Request("temperature_setpoint", logical_side=side, value=int(value)))


async def pause(seconds: float, cancel: asyncio.Event) -> bool:
    if cancel.is_set():
        return True
    try:
        await asyncio.wait_for(cancel.wait(), seconds)
    except TimeoutError:
        return False
    return True


async def build_controller(ctx: BuildContext) -> SutaController:
    stored = ctx.data.get(CONF_BLE_DEVICE_NAME)
    name = stored if isinstance(stored, str) else ctx.advertisement_name or ctx.live_device_name
    return SutaController(ctx.coordinator, name=name, variant=ctx.variant)
