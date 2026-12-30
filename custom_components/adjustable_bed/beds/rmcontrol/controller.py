"""Explicit RMControl 21.3.7 product selection, separate from legacy Richmat.

The accepted product tables supply capabilities, bytes, and gestures. The
packet-construction appendix supplies framing; legacy remote-code heuristics
must never override either input.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Callable, Mapping
from copy import copy
from dataclasses import replace
from datetime import datetime
from functools import partial
from typing import TYPE_CHECKING, Final, Literal, cast

from bleak import BleakClient
from homeassistant.util import dt as dt_util

from ...alarm import AlarmCapability, AlarmError, AlarmRequest
from ...codec import richmat as codec
from ...const import RICHMAT_PROTOCOL_SINGLE, RICHMAT_PROTOCOL_WILINKE, RichmatFeatures
from ...controller_state import StateKey
from ...errors import BedNotConnectedError
from ...execution import NO_EXECUTION_CAPABILITIES, ExecutionCapabilities
from ...profiles.richmat_stop import StopKeys, stop_keys
from ...state_keys import (
    LIGHT_TIMER_OPTION,
    MASSAGE_TIMER_MINUTES,
    UNDER_BED_LIGHTS_ON,
    UNDER_BED_LIGHTS_RGB,
)
from ..base import BedController
from ..catalog_buttons import (
    MUSIC_LOCK_CODE,
    Kind,
    catalog_button,
    classify,
    massage_timer_minutes,
    unique_buttons,
)
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerStateBinarySensorSpec,
    ControllerStateSensorSpec,
    MotorControlSpec,
)
from ..richmat.controller import RichmatController
from ..richmat.key_names import KeyNames, key_names
from ..richmat.labels import function_label, tap_saves
from .profiles import RichmatAction, RichmatProductProfile, get_product_profile
from .protocol import (
    Notification,
    NotificationBuffer,
    RepeatAlarm,
    StateValue,
    build_action,
    build_alarm_time_sync,
    build_anti_snore_config,
    build_anti_snore_switch,
    build_light_color,
    build_light_timer,
    build_repeat_alarm,
    build_single_alarm,
    delete_repeat_alarm,
    query_anti_snore_config,
    query_anti_snore_switch,
    query_repeat_alarms,
    query_sleep_advertisement,
)

if TYPE_CHECKING:
    from bleak.backends.service import BleakGATTServiceCollection

    from ...coordinator import AdjustableBedCoordinator

_LOGGER = logging.getLogger(__name__)
_SLEEP_STATE_KEYS: Final = frozenset(
    f"rmcontrol_anti_snore_{name}" for name in ("in_bed_status", "sleep_status", "stop_music")
)
# Integration readiness budget, not an on-wire protocol interval.
_CAPABILITY_TIMEOUT = 5.0
# The app's serialized queue: writes, sustain repeats and release at least this far apart.
WRITE_SPACING_MS = 100
# Bound an in-flight host GATT operation even while its caller is cancelled.
WRITE_RESPONSE_TIMEOUT = 5.0
_PREFIX = "deviceFunctionItem"
# The catalog actions behind each motor control.
_MOTOR_ACTIONS: Final = {
    "head": ("HeadUp", "HeadDown"),
    "feet": ("FootUp", "FootDown"),
    "pillow": ("PillowUp", "PillowDown"),
    "lumbar": ("LumberUp", "LumberDown"),
    "head_feet": ("HeadAndFootUp", "HeadAndFootDown"),
}
_LOCAL_ACTIONS = frozenset(
    _PREFIX + name
    for name in ("None", "Memory", "MlilyMenu", "PhoneLight", "Clock", "Voice", "Logo")
)
_DESK_PRODUCTS = frozenset({"FWRM", "WFRM"})
_SIDE_VALUES = {"left": 0, "right": 1, "both": 2}
# The app's service table; the last (Nordic UART) entry is unframed.
_TRANSPORTS = tuple(
    (t.service_uuid, t.write_uuid, t.notify_uuid)
    for t in (codec.TRANSPORTS[key] for key in ("w1", "w2", "w3", "w4", "w5", "n1"))
)


async def detect_rmcontrol_transport(client: BleakClient) -> tuple[bool, str, bool]:
    """Require one unambiguous recovered service/write pair and writable role."""
    matches: list[tuple[bool, str, bool]] = []
    for service in client.services:
        for index, (service_uuid, write_uuid, _) in enumerate(_TRANSPORTS):
            if service.uuid.lower() != service_uuid:
                continue
            for characteristic in service.characteristics:
                if characteristic.uuid.lower() != write_uuid:
                    continue
                properties = characteristic.properties
                if "write" not in properties and "write-without-response" not in properties:
                    continue
                matches.append(
                    (
                        index != len(_TRANSPORTS) - 1,
                        write_uuid,
                        "write-without-response" not in properties,
                    )
                )
    if len(matches) != 1:
        raise ValueError("RMControl requires exactly one known writable transport")
    return matches[0]


# Shared wake actions and the product alarm catalog's action names.
_ALARM_ACTIONS: Final = {
    "zero_g": "ZeroGravity",
    "zero_g_2": "ZeroGravity2",
    "flat": "AllMotorDown",
    "flat_reset": "MotorReset",
    "all_up": "AllMotorUp",
    "anti_snore": "AntiSnoring",
    "lounge": "LoungePosition",
    "reading": "ReadingPosition",
    "tv": "TVPosition",
    "yoga": "YogaPosition",
    "memory_1": "MemoryPosition1",
    "memory_2": "MemoryPosition2",
    "memory_3": "MemoryPosition3",
    "memory_5": "MemoryPosition5",
    "massage": "MassageModeAllOn",
    "head_massage": "MassageHeadInstensityStrengthen",
    "foot_massage": "MassageFootInstensityStrengthen",
    "deep_sleep": "DeepSleepPosition",
    "get_up": "HelpGetUpPosition",
    "wake_up": "WakeUp",
}


def _is_transport_action(action: RichmatAction) -> bool:
    return action.action not in _LOCAL_ACTIONS and not action.action.startswith(
        (_PREFIX + "Title", "deviceFunctionSofa")
    )


def _state_key(name: str) -> StateKey[StateValue | None]:
    """A reported ``rmcontrol_<kind>_<field>`` value; ``None`` clears it."""
    return StateKey[StateValue | None](name)


# (entity key, reported state field, unit) of telemetry sensors.
# The protocol version, an unexplained bed mode and the last received alarm
# record (not an authoritative alarm list) stay in diagnostics.
_TELEMETRY_SENSORS: Final = (
    ("light_timer", "light_timer_seconds", "s"),
    ("massage_head_strength", "massage_head_strength", None),
    ("massage_foot_strength", "massage_foot_strength", None),
    ("massage_mode", "massage_mode", None),
    ("massage_frequency", "massage_frequency", None),
    ("music_volume", "music_volume", None),
    ("fan_gear", "fan_gear", None),
    ("aroma_timer", "aroma_timer_value", None),
    ("heating_temperature", "heating_temperature", None),
    ("anti_snore_count", "anti_snore_intervention_count", None),
    ("anti_snore_time", "anti_snore_intervention_time", None),
)
# (entity key, reported state field) of telemetry binary sensors.
_TELEMETRY_FLAGS: Final = (
    ("anti_snore_enabled", "anti_snore_enabled"),
    ("music_playing", "music_playing"),
    ("lock", "lock_locked"),
    ("rgb_motion", "rgb_motion_enabled"),
)
# Reported values a typical user wants on a dashboard.
_ENABLED_TELEMETRY: Final = frozenset(
    {"massage_head_strength", "massage_foot_strength", "massage_mode", "heating_temperature", "lock"}
)


# A gesture's command and whether it holds until STOP.
type Frames = tuple[int, bool]


def _long_press_saves(action: RichmatAction, label: str) -> bool:
    """Whether a long press saves the control's position.

    In this app's vocabulary a preset's or memory's own long operand saves it
    (``66`` saves zero gravity, ``2B`` memory 1).
    """
    if action.long_opcode in (0, action.short_opcode, action.nordic_short_opcode):
        return False
    control = classify(label)
    return control is not None and control.kind in (Kind.PRESET, Kind.MEMORY)


class RmcontrolController(RichmatController):
    """Artifact-derived opt-in app profile without changing legacy controllers."""

    # How the app orders the header of its long frames.
    _record: codec.Record = staticmethod(codec.record_20_len)
    _desk_route = False
    _alarm_actions: Mapping[str, str] = _ALARM_ACTIONS

    def __init__(
        self,
        coordinator: AdjustableBedCoordinator,
        rmcontrol_product: str,
        rmcontrol_side: str = "left",
        is_wilinke: bool = False,
        char_uuid: str | None = None,
        remote_code: str | None = None,
        command_protocol: str | None = None,
        write_with_response: bool = True,
        entry_title: str | None = None,
        configured_name: str | None = None,
        device_name: str | None = None,
        profile: RichmatProductProfile | None = None,
    ) -> None:
        profile = profile or get_product_profile(rmcontrol_product)
        if profile is None:
            raise ValueError(f"Unknown RMControl product: {rmcontrol_product}")
        if profile.code in _DESK_PRODUCTS and not self._desk_route:
            raise ValueError("This RMControl product uses the separate desk protocol")
        if rmcontrol_side not in _SIDE_VALUES:
            raise ValueError(f"Invalid RMControl bed side: {rmcontrol_side}")
        if command_protocol not in (None, RICHMAT_PROTOCOL_SINGLE, RICHMAT_PROTOCOL_WILINKE):
            raise ValueError("RMControl supports only its framed or Nordic app transport")
        self.product_profile = profile
        self._rmcontrol_side = rmcontrol_side
        super().__init__(
            coordinator,
            is_wilinke=is_wilinke,
            char_uuid=char_uuid,
            remote_code=remote_code,
            command_protocol=command_protocol,
            write_with_response=write_with_response,
            entry_title=entry_title,
            configured_name=configured_name,
            device_name=device_name,
        )
        self._features = RichmatFeatures(0)
        self._light_protocol_family = None
        self._last_write_at: float | None = None
        self._reported_capabilities: set[str] = set()
        self._pending_capabilities: set[str] = set()
        self._capabilities_ready = asyncio.Event()
        self._reported_state: dict[str, StateValue] = {}
        self._alarm_records: dict[int, dict[str, StateValue]] = {}
        self._forwarded_state_keys: set[str] = set()
        self._notification_buffer = NotificationBuffer()
        self._notification_privacy = codec.PrivateRecordFilter(
            hide_unknown_fragments=True, check_alarm_commands=True
        )
        self._notify_uuid: str | None = None

    @property
    def key_names(self) -> KeyNames | None:
        # On ONRM and THRM the first memory is the key that other remotes have for Zero gravity.
        memory = self._lookup("MemoryPosition1")
        return key_names(
            self.product_profile.code, words=True,
            presets=(("preset_memory_1", memory.short_opcode if memory else None),),
        )

    @property
    def rmcontrol_product(self) -> str:
        return self.product_profile.code

    @property
    def has_dynamic_controller_entities(self) -> bool:
        return True

    @property
    def controller_entity_discovery_complete(self) -> bool:
        """Return whether probes that gate controller entities have finished.

        Alarm and sleep-advertisement replies only gate services and telemetry.
        The light probe finishes when the bed answers or its timeout expires.
        """
        return "light" not in self._pending_capabilities

    @property
    def _side_value(self) -> int:
        return _SIDE_VALUES[self.command_side or self._rmcontrol_side]

    @property
    def _nordic(self) -> bool:
        return self._command_protocol == RICHMAT_PROTOCOL_SINGLE

    def _build_command(self, command_byte: int) -> bytes:
        return self._action_frame(command_byte)

    def _action_frame(self, command_byte: int, action: str = "") -> bytes:
        return build_action(command_byte, side=self._side_value, nordic=self._nordic, action=action)

    def _build_stop_command(self) -> bytes:
        return self._build_command(codec.STOP)

    @property
    def stop_keys(self) -> StopKeys | None:
        nordic = self._nordic
        return stop_keys(
            {
                action.short_opcode: action.nordic_short_opcode if nordic else action.short_opcode
                for action in self.product_profile.actions
            },
            sends_all_off=self._app_sends_all_off, remote=self.product_profile.code, one_byte=nordic,
        )

    @property
    def _stopped_side(self) -> int | None:
        return None if self._nordic else self._side_value

    @property
    def _app_sends_all_off(self) -> bool:
        return True

    def _format_command_trace_payload(self, command: bytes) -> dict[str, object] | None:
        if codec.PrivateRecordFilter(command_readback=True).feed(command):
            return None
        return super()._format_command_trace_payload(command)

    def _write_link(self) -> tuple[BleakClient | None, BleakGATTServiceCollection | None, int]:
        client = self.client
        services = client.services if client is not None and client.is_connected else None
        return client, services, self._coordinator.connection_generation

    def _require_write_link(
        self,
        client: BleakClient | None,
        services: BleakGATTServiceCollection | None,
        generation: int,
    ) -> None:
        if (
            client is None
            or self.client is not client
            or not client.is_connected
            or self._coordinator.connection_generation != generation
            or client.services is not services
        ):
            raise BedNotConnectedError

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        """Preserve the app's 100 ms serialized queue spacing, including release."""
        cancel = cancel_event if cancel_event is not None else self._coordinator.cancel_command
        loop = asyncio.get_running_loop()
        link = self._write_link()
        for _ in range(repeat_count):
            if cancel is not None and cancel.is_set():
                return
            if self._last_write_at is not None:
                remaining = max(0.0, WRITE_SPACING_MS / 1000 - (loop.time() - self._last_write_at))
                if remaining:
                    await asyncio.sleep(remaining)
            if cancel is not None and cancel.is_set():
                return
            self._last_write_at = loop.time()
            await self._write_gatt_with_retry(
                self.control_characteristic_uuid,
                command,
                cancel_event=cancel,
                response=self._write_with_response,
                expected_client=link[0],
                before_write=partial(self._require_write_link, *link),
                settle_write=True,
                write_timeout=WRITE_RESPONSE_TIMEOUT,
            )

    def _lookup(self, name: str) -> RichmatAction | None:
        action = _PREFIX + name
        details_getter = "get _ detailsPageDisplayList"
        # Native entities represent the app's main details-page controls.
        # Alarm/menu-specific gestures do not override that explicit context.
        if self.product_profile.find_actions(action, getter=details_getter):
            return self.product_profile.resolve_action(action, getter=details_getter)
        return self.product_profile.resolve_action(action)

    def _has(self, name: str, *, long_press: bool = False) -> bool:
        action = self._lookup(name)
        if action is None or not _is_transport_action(action):
            return False
        if long_press:
            return action.operate in ("longPress", "shortAndLongPress")
        return action.operate != "longPress"

    async def _execute(self, name: str, *, long_press: bool = False) -> None:
        selected = self._lookup(name)
        if selected is None:
            raise ValueError("Action is absent or ambiguous for this RMControl product")
        await self.async_execute_product_action(
            selected.action,
            getter=selected.getter,
            occurrence=selected.occurrence,
            long_press=long_press,
        )

    async def async_execute_product_action(
        self,
        action: str,
        *,
        long_press: bool = False,
        getter: str | None = None,
        occurrence: int | None = None,
    ) -> None:
        """Execute one proven catalog occurrence inside the coordinator lock.

        Exact getter/occurrence selection is required for conflicting duplicate
        controls. Sustain presses use the artifact's 100 ms cadence and always
        release with a fresh cancellation event, including failed writes.
        """
        if occurrence is not None:
            if getter is None:
                raise ValueError("An occurrence requires its getter context")
            matches = tuple(
                item
                for item in self.product_profile.find_actions(action, getter=getter)
                if item.occurrence == occurrence
            )
            selected = matches[0] if len(matches) == 1 else None
        else:
            selected = self.product_profile.resolve_action(action, getter=getter)
        if selected is None:
            raise ValueError("Action is absent or ambiguous for this RMControl product")
        if not _is_transport_action(selected):
            raise ValueError("This button cannot be used from Home Assistant")
        if long_press and selected.operate not in ("longPress", "shortAndLongPress"):
            raise ValueError("This product action has no long-press gesture")
        if not long_press and selected.operate == "longPress":
            raise ValueError("This product action requires a long press")
        command, holds = self._frames(selected, long_press)
        if command == MUSIC_LOCK_CODE:
            raise ValueError("This button cannot be used from Home Assistant")
        packet = self._action_frame(command, action)
        await self._send_product_gesture(packet, selected, holds)

    async def _send_product_gesture(self, packet: bytes, action: RichmatAction, holds: bool) -> None:
        if not holds:
            await self.write_command(packet)
            return
        link = self._write_link()
        stop = self._build_stop_command()

        async def release() -> None:
            self._require_write_link(*link)
            await self.write_command(stop, cancel_event=asyncio.Event())

        async with self.releasing(release):
            await self.write_command(
                packet,
                # A leased hold (#483) refreshes until its lease ends.
                repeat_count=self.leased_hold_refreshes(WRITE_SPACING_MS)
                or self._coordinator.motor_pulse_count,
                repeat_delay_ms=WRITE_SPACING_MS,
            )

    def _frames(self, action: RichmatAction, long_press: bool) -> Frames:
        """A gesture's command on this bed's transport, and whether it holds until STOP.

        With the catalog action's name, this decides every frame a press sends.
        """
        if long_press:
            return action.long_opcode, False
        return (
            action.nordic_short_opcode if self._nordic else action.short_opcode,
            action.operate == "sustainPress",
        )

    def _standard_frames(self) -> dict[tuple[str, bool], set[Frames]]:
        """What the bed's own entities send, by catalog action and long press."""
        frames: dict[tuple[str, bool], set[Frames]] = {}

        def add(*names: str, long: bool = False) -> None:
            if all(self._has(name, long_press=long) for name in names):
                for name in names:
                    action = self._lookup(name)
                    assert action is not None
                    frames.setdefault((action.action, long), set()).add(self._frames(action, long))

        for names in _MOTOR_ACTIONS.values():
            add(*names)
        for name in (
            "MotorReset", "ZeroGravity", "AntiSnoring", "TVPosition", "LoungePosition",
            "MassageSwitch", "MassageModeChange",
        ):
            add(name)
        add("MassageModeAllOff", long=self._massage_off_long_press)
        if self.supports_discrete_light_control:
            add("BedLightOn", "BedLightClose")
        else:
            # The toggle button, or the light that toggles to turn off.
            add("BedLight")
        add("SyncOn", "SyncOff")
        add("MassageHeadInstensityStrengthen", "MassageHeadInstensityWeaken")
        add("MassageFootInstensityStrengthen", "MassageFootInstensityWeaken")
        for slot in range(1, self.memory_slot_count + 1):
            add(f"MemoryPosition{slot}")
            if self.is_memory_slot_programmable(slot):
                add(f"MemoryPosition{slot}", long=True)
        for timer in self._massage_timer_actions.values():
            frames.setdefault((timer.action, False), set()).add(self._frames(timer, False))
        return frames

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        """The product's other app controls, one button per distinct command.

        A control sending what an entity already sends (the bed's own entities,
        the massage timer select, another app page's identical copy) has no
        button. The main page comes first, so its copy is the one listed. A copy
        sending something else keeps a disabled button whose name tells it apart.
        """
        specs: list[ControllerButtonSpec | None] = []
        # Same-named controls already listed, by gesture, to tell a copy apart.
        shown = {key: set(group) for key, group in self._standard_frames().items()}
        sent: dict[str, set[Frames]] = {}
        for (name, _long), group in shown.items():
            sent.setdefault(name, set()).update(group)
        actions = self._button_actions()
        saved = {
            self._frames(action, False)[0]: function_label(action.action)
            for action in actions
            if _is_transport_action(action) and tap_saves(action.action, action.short_opcode)
        }
        for action in actions:
            if not _is_transport_action(action):
                continue
            gestures = (
                (False, True)
                if action.operate == "shortAndLongPress"
                else (True,)
                if action.operate == "longPress"
                else (False,)
            )
            getter_key = action.getter.removeprefix("get _ ")
            action_key = action.action.removeprefix("deviceFunction")
            label = function_label(action.action)
            tap_save = tap_saves(action.action, action.short_opcode)
            # Where a tap saves and a long press recalls, each button does what it says.
            swapped = tap_save and len(gestures) == 2 and _long_press_saves(action, label)
            for button_long in gestures:
                long_press = button_long != swapped
                frames = self._frames(action, long_press)
                if frames[0] == MUSIC_LOCK_CODE or frames in sent.setdefault(action.action, set()):
                    continue
                # On this receiver another control's save can have this very code.
                other_save = None if tap_save else saved.get(frames[0])
                sent[action.action].add(frames)
                # H6RM lists each save as a long-only button with the same
                # save code in both fields. There is no alternate tap.
                long_only = action.operate == "longPress"
                saves = (
                    other_save is not None
                    or tap_save and (not long_press or long_only)
                    or long_press and not tap_save and _long_press_saves(action, label)
                )
                group = (action.action, button_long or saves)
                others = set(shown.setdefault(group, set()))
                shown[group].add(frames)

                async def press(
                    ctrl: BedController,
                    item: RichmatAction = action,
                    long: bool = long_press,
                ) -> None:
                    await cast(RmcontrolController, ctrl).async_execute_product_action(
                        item.action,
                        getter=item.getter,
                        occurrence=item.occurrence,
                        long_press=long,
                    )

                name = (
                    "Save " + (other_save or label)
                    if saves
                    else label + (" (long press)" if button_long and not long_only else "")
                )
                if others:
                    # Another command under a listed control's name: an extra.
                    held = any(other[1] for other in others)
                    name += " (short press)" if held and not frames[1] else f" {len(others) + 1}"
                specs.append(
                    catalog_button(
                        # The product-action namespace keeps earlier unique IDs.
                        f"product_action_rmcontrol_{getter_key}_{action_key}_{action.occurrence}"
                        f"_{'long' if button_long else 'short'}".lower(),
                        self._button_name(action, long_press, name),
                        press,
                        key_code=action.long_opcode if long_press else action.short_opcode,
                        kind=Kind.SAVE if saves else Kind.EXTRA if others else None,
                        # Another long operand's effect is unnamed: there to enable.
                        enabled=not (others or other_save)
                        and (not button_long or long_only or bool(saves)),
                    )
                )
        return unique_buttons(specs)

    def _button_actions(self) -> tuple[RichmatAction, ...]:
        return tuple(
            sorted(
                self.product_profile.actions,
                key=lambda action: action.getter != "get _ detailsPageDisplayList",
            )
        )

    def _button_name(self, action: RichmatAction, long_press: bool, name: str) -> str:
        return name

    @property
    def newly_enabled_entities(self) -> frozenset[tuple[str, str]]:
        # A recall or save listed second under its name was once a disabled extra.
        return frozenset(
            ("button", spec.key)
            for spec in self.controller_button_specs
            if spec.entity_registry_enabled_default
        )

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        specs = []
        for spec in super().motor_control_specs:
            names = _MOTOR_ACTIONS[spec.key]
            up, down = (self._lookup(name) for name in names)
            if up is not None and down is not None and all(self._has(name) for name in names):
                specs.append(replace(spec, key_codes=(up.short_opcode, down.short_opcode)))
        return tuple(specs)

    @property
    def execution(self) -> ExecutionCapabilities:
        """Hold until release only where every motor control is a sustain press (#483).

        A short-press product sends one frame and STOP, so a lease could not
        sustain its motion.
        """
        specs = self.motor_control_specs
        if specs and all(
            (action := self._lookup(name)) is not None and action.operate == "sustainPress"
            for spec in specs
            for name in _MOTOR_ACTIONS[spec.key]
        ):
            return super().execution
        return NO_EXECUTION_CAPABILITIES

    @property
    def supports_motor_control(self) -> bool:
        return bool(self.motor_control_specs)

    @property
    def estimated_position_motor_groups(self) -> Mapping[str, tuple[str, ...]]:
        """Catalog movement is not the Richmat remote route; it has no estimates."""
        return {}

    @property
    def has_pillow_support(self) -> bool:
        return self._has("PillowUp") and self._has("PillowDown")

    @property
    def has_lumbar_support(self) -> bool:
        return self._has("LumberUp") and self._has("LumberDown")

    @property
    def _has_head_feet_support(self) -> bool:
        return self._has("HeadAndFootUp") and self._has("HeadAndFootDown")

    @property
    def supports_preset_flat(self) -> bool:
        return self._has("MotorReset")

    @property
    def supports_preset_zero_g(self) -> bool:
        return self._has("ZeroGravity")

    @property
    def supports_preset_anti_snore(self) -> bool:
        return self._has("AntiSnoring")

    @property
    def supports_preset_tv(self) -> bool:
        return self._has("TVPosition")

    @property
    def supports_preset_lounge(self) -> bool:
        return self._has("LoungePosition")

    @property
    def memory_slot_count(self) -> int:
        # Standard entities assume contiguous numbering. Sparse/ambiguous slots
        # remain available as exact getter-specific product buttons.
        count = 0
        for slot in range(1, 6):
            if not self._has(f"MemoryPosition{slot}"):
                break
            count = slot
        return count

    @property
    def memory_slot_names(self) -> tuple[str | None, ...]:
        return ()

    @property
    def supports_memory_presets(self) -> bool:
        return self.memory_slot_count > 0

    @property
    def supports_memory_programming(self) -> bool:
        return any(
            self.is_memory_slot_programmable(slot) for slot in range(1, self.memory_slot_count + 1)
        )

    def is_memory_slot_programmable(self, memory_num: int) -> bool:
        return 1 <= memory_num <= self.memory_slot_count and self._has(
            f"MemoryPosition{memory_num}", long_press=True
        )

    @property
    def supports_lights(self) -> bool:
        return any(self._has(n) for n in ("BedLight", "BedLightOn", "BedLightClose"))

    @property
    def supports_light_toggle_control(self) -> bool:
        return self._has("BedLight")

    @property
    def supports_discrete_light_control(self) -> bool:
        return self._has("BedLightOn") and self._has("BedLightClose")

    @property
    def supports_explicit_light_on_control(self) -> bool:
        return self._has("BedLightOn")

    @property
    def supports_synchro(self) -> bool:
        return self._has("SyncOn") and self._has("SyncOff")

    @property
    def supports_massage(self) -> bool:
        return any(
            a.action.startswith(_PREFIX + "Massage") and _is_transport_action(a)
            for a in self.product_profile.actions
        )

    @property
    def auto_enable_massage(self) -> bool:
        return self.supports_massage

    @property
    def _massage_timer_actions(self) -> dict[int, RichmatAction]:
        """The main-page fixed-duration massage timers, by their minutes.

        A product with a single duration keeps its button.
        """
        timers: dict[int, RichmatAction] = {}
        for item in self.product_profile.actions:
            minutes = massage_timer_minutes(item.action)
            if minutes is None or minutes in timers:
                continue
            action = self._lookup(item.action.removeprefix(_PREFIX))
            if action is not None and _is_transport_action(action) and action.operate == "shortPress":
                timers[minutes] = action
        return timers if len(timers) > 1 else {}

    # Each timer control sets its duration, so they are one timer select.
    @property
    def supports_massage_timer(self) -> bool:
        return bool(self._massage_timer_actions)

    @property
    def massage_timer_options(self) -> list[int]:
        return sorted(self._massage_timer_actions)

    @property
    def massage_timer_can_turn_off(self) -> bool:
        # No timer control turns the timer off.
        return False

    async def set_massage_timer(self, minutes: int) -> None:
        action = self._massage_timer_actions.get(minutes)
        if action is None:
            raise ValueError("Choose a massage timer this product offers")
        # The bed reports no timer.
        with self.sent_state(MASSAGE_TIMER_MINUTES(minutes)):
            await self.async_execute_product_action(
                action.action, getter=action.getter, occurrence=action.occurrence
            )

    @property
    def supports_massage_toggle_control(self) -> bool:
        return self._has("MassageSwitch")

    @property
    def supports_massage_off_control(self) -> bool:
        return self._has("MassageModeAllOff", long_press=self._massage_off_long_press)

    @property
    def _massage_off_long_press(self) -> bool:
        return False

    @property
    def supports_head_massage_toggle_control(self) -> bool:
        return False

    @property
    def supports_head_massage_intensity_step_control(self) -> bool:
        return self._has("MassageHeadInstensityStrengthen") and self._has(
            "MassageHeadInstensityWeaken"
        )

    @property
    def supports_foot_massage_toggle_control(self) -> bool:
        return False

    @property
    def supports_foot_massage_intensity_step_control(self) -> bool:
        return self._has("MassageFootInstensityStrengthen") and self._has(
            "MassageFootInstensityWeaken"
        )

    @property
    def supports_massage_mode_step_control(self) -> bool:
        return self._has("MassageModeChange")

    async def move_head_up(self) -> None:
        await self._execute("HeadUp")

    async def move_head_down(self) -> None:
        await self._execute("HeadDown")

    async def move_feet_up(self) -> None:
        await self._execute("FootUp")

    async def move_feet_down(self) -> None:
        await self._execute("FootDown")

    async def move_legs_up(self) -> None:
        await self.move_feet_up()

    async def move_legs_down(self) -> None:
        await self.move_feet_down()

    async def move_pillow_up(self) -> None:
        await self._execute("PillowUp")

    async def move_pillow_down(self) -> None:
        await self._execute("PillowDown")

    async def move_lumbar_up(self) -> None:
        await self._execute("LumberUp")

    async def move_lumbar_down(self) -> None:
        await self._execute("LumberDown")

    async def move_head_feet_up(self) -> None:
        await self._execute("HeadAndFootUp")

    async def move_head_feet_down(self) -> None:
        await self._execute("HeadAndFootDown")

    async def preset_flat(self) -> None:
        await self._execute("MotorReset")

    async def preset_zero_g(self) -> None:
        await self._execute("ZeroGravity")

    async def preset_anti_snore(self) -> None:
        await self._execute("AntiSnoring")

    async def preset_tv(self) -> None:
        await self._execute("TVPosition")

    async def preset_lounge(self) -> None:
        await self._execute("LoungePosition")

    async def program_lounge(self) -> None:
        await self._execute("LoungePosition", long_press=True)

    async def preset_memory(self, memory_num: int) -> None:
        if not 1 <= memory_num <= self.memory_slot_count:
            raise ValueError("This bed has no such memory position")
        await self._execute(f"MemoryPosition{memory_num}")

    async def program_memory(self, memory_num: int) -> None:
        if not self.is_memory_slot_programmable(memory_num):
            raise ValueError("This memory position cannot be saved")
        await self._execute(f"MemoryPosition{memory_num}", long_press=True)

    async def lights_toggle(self) -> None:
        await self._execute("BedLight")

    async def lights_on(self) -> None:
        await self._execute("BedLightOn")

    async def lights_off(self) -> None:
        await self._execute("BedLightClose" if self._has("BedLightClose") else "BedLight")

    async def massage_toggle(self) -> None:
        await self._execute("MassageSwitch")

    async def massage_off(self) -> None:
        await self._execute("MassageModeAllOff", long_press=self._massage_off_long_press)

    async def massage_head_up(self) -> None:
        await self._execute("MassageHeadInstensityStrengthen")

    async def massage_head_down(self) -> None:
        await self._execute("MassageHeadInstensityWeaken")

    async def massage_foot_up(self) -> None:
        await self._execute("MassageFootInstensityStrengthen")

    async def massage_foot_down(self) -> None:
        await self._execute("MassageFootInstensityWeaken")

    async def massage_mode_step(self) -> None:
        await self._execute("MassageModeChange")

    async def set_synchro(self, enabled: bool) -> None:
        await self._execute("SyncOn" if enabled else "SyncOff")

    @property
    def supports_rmcontrol_alarm(self) -> bool:
        return self.rmcontrol_product == "PNRN" or (
            "alarm" in self._reported_capabilities and self._has_alarm_catalog
        )

    @property
    def _has_alarm_catalog(self) -> bool:
        return "get _ alarmList" in self.product_profile.getter_names

    @property
    def supports_rmcontrol_single_alarm(self) -> bool:
        return (
            self.supports_rmcontrol_alarm
            and not self.product_profile.settings.is_support_repeat_alarm
        )

    @property
    def supports_rmcontrol_repeat_alarm(self) -> bool:
        return (
            self.supports_rmcontrol_alarm and self.product_profile.settings.is_support_repeat_alarm
        )

    @property
    def supports_rmcontrol_alarm_time_sync(self) -> bool:
        return self._has_alarm_catalog

    @property
    def supports_rmcontrol_anti_snore(self) -> bool:
        return (
            self.product_profile.settings.rmc_sleep_monitoring_type == "deviceSleepMonitoringBle"
            and self.rmcontrol_product in {"HNRN", "HQRN", "HSRN", "HURN", "M7RN", "MJRN"}
            and "sleep_advertisement" in self._reported_capabilities
        )

    @property
    def supports_light_color_control(self) -> bool:
        return (
            "light" in self._reported_capabilities
            and self.product_profile.settings.is_have_light_strip
            and (self.supports_discrete_light_control or self.supports_light_toggle_control)
        )

    @property
    def light_color_control_pending(self) -> bool:
        return self.light_timer_pending and (
            self.supports_discrete_light_control or self.supports_light_toggle_control
        )

    @property
    def _light_palette(self) -> tuple[tuple[int, int, int], ...]:
        if (
            self.product_profile.settings.bed_light_display_type
            == "deviceBedLightDisplayCircleEightColorValue"
        ):
            return (
                (255, 255, 0),
                (0, 255, 0),
                (0, 127, 255),
                (0, 0, 255),
                (139, 0, 255),
                (255, 255, 255),
                (255, 0, 0),
                (255, 165, 0),
            )
        return ()

    @property
    def default_light_rgb_color(self) -> tuple[int, int, int] | None:
        value = self._reported_state.get("rmcontrol_rgb_rgb")
        if isinstance(value, tuple) and len(value) == 3:
            return value[0], value[1], value[2]
        return None

    @property
    def supports_light_timer(self) -> bool:
        return (
            "light" in self._reported_capabilities
            and self.product_profile.settings.is_have_light_strip
        )

    @property
    def light_timer_pending(self) -> bool:
        return (
            "light" not in self._reported_capabilities
            and self.product_profile.settings.is_have_light_strip
        )

    @property
    def light_timer_options(self) -> list[str]:
        return (
            ["Always On", *(f"{minute} min" for minute in range(1, 16))]
            if self.supports_light_timer
            else []
        )

    def _reported_light_timer(self, seconds: object) -> str | None:
        """The timer option for the time the bed reports."""
        if seconds in (0, 65535):
            return "Always On"
        if isinstance(seconds, int) and 60 <= seconds <= 900 and seconds % 60 == 0:
            return f"{seconds // 60} min"
        return None

    def _accept_notification(self, notification: Notification) -> None:
        """Accept only semantic fields validated by the protocol decoder."""
        if notification.kind == "capability":
            self._reported_capabilities.update(
                name for name, value in notification.values.items() if value is True
            )
        elif notification.kind == "rgb":
            self._reported_capabilities.add("rgb_light")
        elif notification.kind == "light_timer":
            self._reported_capabilities.add("light_timer")
        elif notification.kind == "anti_snore":
            if "sleep_advertisement" in notification.values:
                self._reported_capabilities.add("sleep_advertisement")
        elif notification.kind in ("repeat_alarm", "single_alarm"):
            alarm_id = notification.values.get("alarm_id")
            if isinstance(alarm_id, int) and 1 <= alarm_id <= 7:
                self._alarm_records[alarm_id] = dict(notification.values)
        self._pending_capabilities.difference_update(self._reported_capabilities)
        if not self._pending_capabilities:
            self._capabilities_ready.set()
        updates = {
            f"rmcontrol_{notification.kind}_{name}": value
            for name, value in notification.values.items()
        }
        self._reported_state.update(updates)
        forwarded = [_state_key(name)(value) for name, value in updates.items()]
        if notification.kind == "rgb" and "rgb" in notification.values:
            rgb = notification.values["rgb"]
            # The light treats anything but three channels as unknown.
            forwarded.append(
                UNDER_BED_LIGHTS_RGB(
                    (rgb[0], rgb[1], rgb[2]) if isinstance(rgb, tuple) and len(rgb) == 3 else None
                )
            )
        if notification.kind in ("rgb", "white_light") and "on" in notification.values:
            forwarded.append(UNDER_BED_LIGHTS_ON(bool(notification.values["on"])))
        if notification.kind == "light_timer":
            forwarded.append(
                LIGHT_TIMER_OPTION(self._reported_light_timer(notification.values.get("seconds")))
            )
        self._forwarded_state_keys.update(updates)
        self.forward_controller_state_updates(*forwarded)

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        alarm_actions = sorted(
            {
                item.action
                for item in self.product_profile.actions
                if item.getter == "get _ alarmList" and _is_transport_action(item)
            }
        )
        return {
            **super().protocol_diagnostics,
            "rmcontrol_product": self.rmcontrol_product,
            "product_settings": self.product_profile.settings._asdict(),
            "light_rgb_palette": self._light_palette,
            "side": self._rmcontrol_side,
            "transport": "nordic" if self._nordic else "framed",
            "capabilities": sorted(self._reported_capabilities),
            # In bed and asleep, and the flag derived from both, stay out of
            # files users post publicly.
            "state": {
                key: value
                for key, value in self._reported_state.items()
                if key not in _SLEEP_STATE_KEYS
            },
            "alarm_actions": alarm_actions,
            # A sequence of last-received observations, not an authoritative
            # current-device alarm list. The parser proves no end-of-list marker.
            "last_received_alarm_records": dict(self._alarm_records),
        }

    @property
    def retained_entity_keys(self) -> frozenset[tuple[str, str]]:
        # Telemetry appears once the bed first reports it; the light and its
        # timer once the light probe answers.
        keys = {("sensor", "rmcontrol_" + key) for key, _field, _unit in _TELEMETRY_SENSORS}
        keys.update(("binary_sensor", "rmcontrol_" + key) for key, _field in _TELEMETRY_FLAGS)
        if self.light_timer_pending:
            keys.add(("select", "light_timer"))
        if self.light_color_control_pending:
            keys.add(("light", "under_bed_lights"))
        return frozenset(keys)

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return tuple(
            ControllerStateSensorSpec(
                key="rmcontrol_" + key,
                translation_key="rmcontrol_" + key,
                state_key=_state_key("rmcontrol_" + field),
                icon="mdi:information-outline",
                native_unit_of_measurement=unit,
                entity_registry_enabled_default=key in _ENABLED_TELEMETRY,
            )
            for key, field, unit in _TELEMETRY_SENSORS
            if "rmcontrol_" + field in self._reported_state
        )

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        return tuple(
            ControllerStateBinarySensorSpec(
                key="rmcontrol_" + key,
                translation_key="rmcontrol_" + key,
                state_key=_state_key("rmcontrol_" + field),
                icon="mdi:information-outline",
                entity_registry_enabled_default=key in _ENABLED_TELEMETRY,
            )
            for key, field in _TELEMETRY_FLAGS
            if "rmcontrol_" + field in self._reported_state
        )

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        """Subscribe the exact transport role, then run the recovered menu probes."""
        if self._notify_uuid is not None:
            self._notify_callback = callback
            return
        client = self.client
        if client is None or not client.is_connected:
            raise ConnectionError("Not connected to RMControl device")
        notify_uuid = next(
            (notify for _, write, notify in _TRANSPORTS if write == self._char_uuid.lower()), None
        )
        if notify_uuid is None:
            raise ValueError("Unknown RMControl notification transport")
        characteristic = client.services.get_characteristic(notify_uuid)
        if characteristic is None or "notify" not in characteristic.properties:
            raise ValueError("RMControl notification characteristic is unavailable")
        self._reset_session()
        self._notify_callback = callback

        def receive(_sender: object, data: bytearray) -> None:
            payload = bytes(data)
            self._forward_notification(notify_uuid, payload)
            for notification in self._notification_buffer.feed(payload):
                self._accept_notification(notification)

        async with self.ble_lock:
            await client.start_notify(notify_uuid, receive)
        self._notify_uuid = notify_uuid
        await self._probe_menus()

    def _forward_notification(self, uuid: str, payload: bytes) -> None:
        self.forward_raw_notification(
            uuid, payload, log_payload=not self._notification_privacy.feed(payload)
        )

    def capture_filter(self) -> tuple[str, codec.PrivateRecordFilter] | None:
        """Seed an independent diagnostic capture at the current notification boundary."""
        if self._notify_uuid is None:
            return None
        return self._notify_uuid.lower(), copy(self._notification_privacy)

    def _reset_session(self) -> None:
        """Forget what the previous connection reported and list the replies to wait for."""
        self._notification_buffer.clear()
        self._notification_privacy = codec.PrivateRecordFilter(
            hide_unknown_fragments=True, check_alarm_commands=True
        )
        self._reported_capabilities.clear()
        self._pending_capabilities = set()
        if self.product_profile.settings.is_have_light_strip:
            self._pending_capabilities.add("light")
        if self._has_alarm_catalog:
            self._pending_capabilities.add("alarm")
        if self.product_profile.settings.rmc_sleep_monitoring_type == "deviceSleepMonitoringBle":
            self._pending_capabilities.add("sleep_advertisement")
        self._capabilities_ready.clear()
        if not self._pending_capabilities:
            self._capabilities_ready.set()
        self._reported_state.clear()
        self._alarm_records.clear()
        previous_keys = self._forwarded_state_keys | {
            key for key in self._coordinator.controller_state if key.startswith("rmcontrol_")
        }
        self._forwarded_state_keys = set()
        self.forward_controller_state_updates(
            *(_state_key(name)(None) for name in sorted(previous_keys)),
            UNDER_BED_LIGHTS_RGB(None),
            UNDER_BED_LIGHTS_ON(None),
            LIGHT_TIMER_OPTION(None),
        )

    def _query(self, action: str, code: int = 1) -> bytes:
        """One of the app's fixed frames: its exit limit or a question about a menu."""
        return self._action_frame(code, _PREFIX + action)

    def _clock_frames(self, now: datetime) -> tuple[bytes, ...]:
        """How the app sets the bed's clock."""
        return build_alarm_time_sync(now, build=self._record)

    def _repeat_alarm_frame(self, alarm: RepeatAlarm) -> bytes:
        return build_repeat_alarm(alarm, build=self._record)

    async def _startup_frames(self) -> AsyncIterator[bytes]:
        """The app's frames after subscribing, each built when it is sent."""
        yield self._query("ExitLimit", 0)
        if self._has_alarm_catalog:
            for frame in self._clock_frames(dt_util.now()):
                yield frame
        if self.product_profile.settings.rmc_sleep_monitoring_type == "deviceSleepMonitoringBle":
            yield query_sleep_advertisement(build=self._record)
        yield self._query("CheckClock")
        yield self._query("CheckLight")

    async def _write_startup_frame(self, frame: bytes) -> None:
        await self.write_command(frame)

    async def _probe_menus(self) -> None:
        """Send the app's startup frames, then wait for the menus the product can show."""
        try:
            async for frame in self._startup_frames():
                await self._write_startup_frame(frame)
            try:
                async with asyncio.timeout(_CAPABILITY_TIMEOUT):
                    await self._capabilities_ready.wait()
            except TimeoutError:
                # Some beds omit optional menu replies, and a bed without a light
                # never answers its probe: discovery ends without it. Basic
                # controls stay usable, the light rows stay retained, and a late
                # reply still arrives through the same callback.
                _LOGGER.debug("RMControl capability probes unanswered: %s", self._pending_capabilities)
                self._pending_capabilities.clear()
        except BaseException:
            try:
                await self.stop_notify()
            except Exception:
                _LOGGER.debug("Failed to unsubscribe after RMControl setup failure", exc_info=True)
            raise

    async def stop_notify(self) -> None:
        notify_uuid = self._notify_uuid
        self._notify_uuid = None
        self._notify_callback = None
        self._notification_buffer.clear()
        client = self.client
        if notify_uuid is not None and client is not None and client.is_connected:
            async with self.ble_lock:
                await client.stop_notify(notify_uuid)

    def _require_alarm(self, *, repeat: bool) -> None:
        supported = (
            self.supports_rmcontrol_repeat_alarm if repeat else self.supports_rmcontrol_single_alarm
        )
        if not supported:
            raise NotImplementedError("This product has not advertised this RMControl alarm type")

    @property
    def alarm_capability(self) -> AlarmCapability | None:
        if not self.supports_rmcontrol_alarm:
            return None
        repeat = self.supports_rmcontrol_repeat_alarm
        return AlarmCapability(
            wake_actions=tuple(
                action
                for action, name in self._alarm_actions.items()
                if self._alarm_action_available(name)
            ),
            # Repeating products keep seven numbered alarms; others count down once.
            weekdays=repeat,
            slots=7 if repeat else 1,
            requires_slot=repeat,
            # The app always asks which action the alarm runs.
            requires_wake_action=True,
        )

    def _alarm_action_available(self, name: str) -> bool:
        try:
            self._alarm_command(name)
        except ValueError:
            return False
        return True

    def _alarm_action(self, alarm: AlarmRequest) -> str:
        action = self._alarm_actions.get(alarm.wake_action)
        if action is None:
            raise ValueError("Choose a wake action this bed offers")
        return action

    def validate_alarm(self, alarm: AlarmRequest) -> None:
        if alarm.enabled:
            self.validate_rmcontrol_alarm_action(self._alarm_action(alarm))
            if self.supports_rmcontrol_repeat_alarm and not alarm.weekdays:
                raise AlarmError(
                    "alarm_weekdays_required", "Choose at least one day for this bed's repeating alarms"
                )

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        action = self._alarm_action(alarm) if alarm.enabled else None
        if not self.supports_rmcontrol_repeat_alarm:
            if action is not None:
                await self.rmcontrol_single_alarm(alarm.minutes_until(dt_util.now()), action)
            else:
                await self.rmcontrol_single_alarm(0, None)
        elif action is not None:
            await self.rmcontrol_repeat_alarm(
                alarm.slot, alarm.hour, alarm.minute, alarm.weekdays, action
            )
        else:
            await self.rmcontrol_delete_alarm(alarm.slot)

    @property
    def supports_clock_sync(self) -> bool:
        return self.supports_rmcontrol_alarm_time_sync

    async def sync_clock(self) -> None:
        await self.rmcontrol_sync_alarm_time(dt_util.now())

    def validate_rmcontrol_alarm_action(self, action: str) -> None:
        """Reject actions absent or ambiguous in this product before any target writes."""
        self._alarm_command(action)

    def _alarm_command(self, action: str) -> int:
        name = action if action.startswith("deviceFunction") else _PREFIX + action
        matches = tuple(
            item
            for item in self.product_profile.find_actions(name)
            if item.getter == "get _ alarmList" and _is_transport_action(item)
        )
        commands = {item.short_opcode for item in matches}
        if len(commands) != 1:
            raise ValueError("Alarm action is absent or ambiguous in the product's alarm catalog")
        return commands.pop()

    async def rmcontrol_single_alarm(self, minutes: int, action: str | None) -> None:
        for frame in self._single_alarm_frames(minutes, action):
            await self.write_command(frame)

    def _single_alarm_frames(self, minutes: int, action: str | None) -> tuple[bytes, bytes]:
        self._require_alarm(repeat=False)
        if action is None and minutes != 0:
            raise ValueError("An active alarm requires an action")
        if action is not None and minutes == 0:
            raise ValueError("Use no action when cancelling the alarm")
        return build_single_alarm(
            minutes, self._alarm_command(action) if action is not None else 0
        )

    async def rmcontrol_repeat_alarm(
        self,
        alarm_id: int,
        hour: int,
        minute: int,
        weekdays: tuple[int, ...],
        action: str,
    ) -> None:
        self._require_alarm(repeat=True)
        alarm = self._repeat_alarm_record(alarm_id, hour, minute, weekdays, action)
        await self.write_command(self._repeat_alarm_frame(alarm))

    def _repeat_alarm_record(
        self, alarm_id: int, hour: int, minute: int, weekdays: tuple[int, ...], action: str,
    ) -> RepeatAlarm:
        if any(
            isinstance(day, bool) or not isinstance(day, int) or not 0 <= day <= 6
            for day in weekdays
        ):
            raise ValueError("Weekdays must use Monday=0 through Sunday=6")
        # Bit 0 is the alarm's on/off switch.
        mask = 1 | sum(1 << (7 - day) for day in set(weekdays))
        return RepeatAlarm(alarm_id, hour, minute, self._alarm_command(action), mask)

    async def rmcontrol_delete_alarm(self, alarm_id: int) -> None:
        self._require_alarm(repeat=True)
        frame = delete_repeat_alarm(alarm_id, build=self._record)
        # Invalidate the old observation; this does not assert device deletion.
        self._alarm_records.pop(alarm_id, None)
        if self._reported_state.get("rmcontrol_repeat_alarm_alarm_id") == alarm_id:
            previous_keys = [
                name for name in self._reported_state if name.startswith("rmcontrol_repeat_alarm_")
            ]
            for key in previous_keys:
                self._reported_state.pop(key)
            self.forward_controller_state_updates(
                *(_state_key(name)(None) for name in previous_keys)
            )
        await self.write_command(frame)

    async def rmcontrol_query_alarms(self) -> None:
        self._require_alarm(repeat=True)
        self._clear_repeat_alarm_observations()
        await self.write_command(query_repeat_alarms(build=self._record))

    def _clear_repeat_alarm_observations(self) -> None:
        self._alarm_records.clear()
        previous_keys = [
            name for name in self._reported_state if name.startswith("rmcontrol_repeat_alarm_")
        ]
        for key in previous_keys:
            self._reported_state.pop(key)
        if previous_keys:
            self.forward_controller_state_updates(
                *(_state_key(name)(None) for name in previous_keys)
            )

    async def rmcontrol_sync_alarm_time(self, now: datetime) -> None:
        if not self.supports_rmcontrol_alarm_time_sync:
            raise NotImplementedError(
                "This product has no RMControl alarm time synchronization route"
            )
        for frame in self._clock_frames(now):
            await self.write_command(frame)

    def _require_anti_snore(self) -> None:
        if not self.supports_rmcontrol_anti_snore:
            raise NotImplementedError("This device has not advertised anti-snore control support")

    async def rmcontrol_anti_snore_switch(self, enabled: bool) -> None:
        self._require_anti_snore()
        await self.write_command(build_anti_snore_switch(enabled, build=self._record))

    async def rmcontrol_anti_snore_config(self, mode: Literal["count", "time"], value: int) -> None:
        self._require_anti_snore()
        await self.write_command(build_anti_snore_config(mode, value, build=self._record))

    def validate_anti_snore_config(self, mode: Literal["count", "time"], value: int | float) -> None:
        build_anti_snore_config(mode, int(value), build=self._record)

    async def rmcontrol_query_anti_snore(self) -> None:
        self._require_anti_snore()
        for frame in (
            query_anti_snore_switch(build=self._record),
            query_anti_snore_config(build=self._record),
        ):
            await self.write_command(frame)

    async def set_light_color(self, rgb_color: tuple[int, int, int]) -> None:
        if not self.supports_light_color_control:
            raise NotImplementedError("This device has not advertised RGB light support")
        if self._light_palette and rgb_color not in self._light_palette:
            raise ValueError(
                "This product supports only the eight RGB colors listed in diagnostics"
            )
        await self.write_command(build_light_color(rgb_color))

    async def set_light_timer(self, timer_option: str) -> None:
        if timer_option not in self.light_timer_options:
            raise ValueError("Unsupported RMControl light timer option")
        seconds = 0 if timer_option == "Always On" else int(timer_option.split()[0]) * 60
        await self.write_command(build_light_timer(seconds))
