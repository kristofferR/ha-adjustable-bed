"""Richmat's download-page remotes: every key named after the picture the app draws."""

from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import replace
from datetime import time
from functools import partial
from typing import TYPE_CHECKING, Final

from bleak import BleakClient
from bleak.backends.characteristic import BleakGATTCharacteristic

from ...alarm import AlarmCapability, AlarmRequest
from ...card import CARD_HIDDEN
from ...codec import richmat as codec
from ...command_scheduler import Delivery, delivered, note_frame_skipped
from ...const import CONF_MOTOR_PULSE_COUNT
from ...controller_state import StateKey
from ...errors import failed, invalid
from ...profiles import richmat_page_apps as profile
from ...profiles.richmat_drawn_names import drawn_name
from ...profiles.richmat_resource_apps import AppProfile
from ...profiles.richmat_stop import StopKeys, stop_keys
from ...state_keys import MASSAGE_TIMER_MINUTES
from ..base import BedController, require_controller
from ..cancellation import settled
from ..catalog_buttons import (
    MUSIC_LOCK_CODE,
    Kind,
    catalog_button,
    on_off_switch,
    save_button,
    unique_buttons,
)
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerHoldSpec,
    ControllerNumberSpec,
    ControllerSelectSpec,
    ControllerStateSensorSpec,
    ControllerSwitchSpec,
)
from ..richmat.key_names import KeyNames, key_names
from ..richmat_stop import ends_position
from . import resource_protocol as p
from .caller import transition
from .controller import RELEASE_BUTTON, control_node
from .innova_control import InnovaControlController
from .profiles import KEY_PREFIX, VOICE_NODE, Control
from .protocol import FAST_TICK_MS, LAMP_QUERY, TICK_MS, Wire, control, direct
from .resource_controller import LAMP_TIMEOUT
from .transport import Transport, select_first

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator

RELEASE_KEY: Final = RELEASE_BUTTON.key
COLOUR_LIGHT_KEY: Final = f"{KEY_PREFIX}colour_light"

# What a key's code does, whatever the key shows. Every other code recalls a position.
_MOTORS: Final = frozenset({
    0x24, 0x25, 0x26, 0x27, 0x29, 0x2A, 0x3F, 0x40, 0x41, 0x42, 0x43, 0x44,
    0x5B, 0x5C, 0x71, 0x72, 0x73, 0x74, 0x96, 0x97, 0xD0, 0xD1,
})
_MASSAGE: Final = frozenset({
    0x11, *range(0x32, 0x3B), *range(0x47, 0x50), 0x5A, 0x5D, 0x5E, 0x5F, 0x61, 0x63, 0x67, 0x68, 0x6F,
    0x76, 0x90, *range(0xA1, 0xA6),
})
_AUDIO: Final = frozenset({0xB7, 0xB8, 0xB9, *range(0xD2, 0xD9)})
_EXTRA: Final = frozenset({0x3B, 0x62, 0x84, 0xCB})
# These store the current position over the one a preset or memory key recalls.
SAVES: Final = frozenset({
    0x2B, 0x2C, 0x2D, 0x64, 0x65, 0x66, 0x69, 0x6A, 0x8D, 0x8F, 0x92, 0x94, 0x95,
    0xB3, 0xBB, 0xF1, 0xF3, 0xF5, 0xF7,
})
LOCK: Final = 0x84
# Held on AERM and ALRM, it stores the lumbar position.
_LUMBAR_SAVE: Final = 0x92
_SYNC_ON: Final = 0xBC
_SYNC_OFF: Final = 0xBD
_LIGHT: Final = 0x3C
_LIGHT_OFF: Final = 0x75
# Names that say the key switches how the remote works, not that it moves the bed.
_MODE_NAMES: Final = frozenset({"Release mode", "Hold mode", "Synced bed operation", "Program"})
# Alarm presets of LQRM that no other classic app offers.
_MORE_WAKES: Final = {0x85: "wake_up", 0xF4: "memory_5"}
_TIMER: Final = re.compile(r"Massage timer (\d+) (minutes|hours)")

# The timer page of Y6RM: its keys by the minutes they show.
_POPUP: Final = {10: "15", 20: "30", 30: "45"}
_FAN_TIMER: Final = {0: "Fan timer off", 2: "Fan timer 2 hours", 3: "Fan timer 3 hours", 5: "Fan timer 5 hours"}


# Genesis Control's test of the bed's parts, and what the bed reports about them.
SELF_TEST_QUERY: Final = direct(0x21)
SELF_TEST_START: Final = direct(0x22, 0x01, 0x01)
SELF_TEST_STOP: Final = direct(0x22, 0xFF, 0x01)
SELF_TEST: Final = StateKey[str | None]("richmat_page_self_test")
SELF_TEST_PARTS: Final = StateKey[dict[str, str]]("richmat_page_self_test_parts")
_PARTS: Final = {
    0x24: "head_motor", 0x26: "foot_motor", 0x3F: "pillow_motor", 0x41: "lumbar_motor",
    0x71: "motor_5", 0x4C: "head_massage", 0x4E: "foot_massage", 0x3C: "under_bed_light",
    0x76: "usb", 0x99: "sync",
}
_PART_STATES: Final = {0: "fault", 1: "good", 2: "warning", 3: "fault"}


def _code(text: str | None) -> int | None:
    return None if text is None else int(text, 16)


def _kind(control: Control, name: str) -> Kind | None:
    """What a key is, from its code; the name decides where one code does two things."""
    code = _code(control.short or control.long)
    if name == "Stop":
        return None
    if name == "Factory reset":
        return Kind.EXTRA
    if name == "Lounge":
        # O2RM's key sends a code others use for massage.
        return Kind.PRESET
    if control.short is None and control.long is None:
        # GVRM's keys have only older codes, which mean something else on other remotes.
        return None
    if name in _MODE_NAMES or code in _EXTRA:
        return Kind.EXTRA
    if name.startswith("Fan ") or name.endswith(" fan"):
        return Kind.CLIMATE
    if code in _MOTORS:
        return Kind.MOTOR
    if code in _MASSAGE:
        return Kind.MASSAGE
    if code in (_LIGHT, _LIGHT_OFF):
        return Kind.LIGHT
    if code in _AUDIO:
        return Kind.AUDIO
    return Kind.MEMORY if re.fullmatch(r"Memory \d", name) else Kind.PRESET


def _save_name(name: str) -> str:
    """"Save flat" for a FLAT key whose long press overwrites the position it recalls."""
    if name.startswith("Save "):
        return name
    return f"Save {name if name[:2].isupper() else name[0].lower() + name[1:]}"


async def _refuse(_controller: BedController) -> None:
    raise invalid("button_confirmation_required")


async def _press(controller: BedController, *, layout: str, node: int) -> None:
    await _own(controller, layout).execute_action(node)


async def _sync(controller: BedController, *, layout: str, code: int) -> None:
    await _own(controller, layout).press_code(code)


async def _press_long(controller: BedController, *, layout: str, node: int) -> None:
    await _own(controller, layout).execute_action(node, long=True)


async def _save(controller: BedController, *, layout: str, node: int) -> None:
    await _own(controller, layout).save_position(node)


async def _colour_light(controller: BedController) -> None:
    await require_controller(controller, PageAppController).toggle_colour_light()


async def _self_test(controller: BedController, *, start: bool) -> None:
    await require_controller(controller, PageAppController).run_self_test(start=start)


async def _request(controller: BedController, *, layout: str, request: p.Request) -> None:
    await _own(controller, layout).execute_request(request)


def _own(controller: BedController, layout: str) -> PageAppController:
    ctrl = require_controller(controller, PageAppController)
    if ctrl.layout != layout:
        # The button belongs to the remote it was drawn on.
        raise failed("bed_changed")
    return ctrl


class PageAppController(InnovaControlController):
    """One remote of one build. Session, settings and parser are Innova Control's."""

    def __init__(
        self,
        coordinator: AdjustableBedCoordinator,
        *,
        app: str,
        device_name: str | None = None,
    ) -> None:
        self.page_app = profile.APPS[app]
        super().__init__(
            coordinator,
            app=app,
            app_profile=AppProfile(self.page_app.name),
            device_name=device_name,
        )
        self.startup_ms = self.page_app.startup_ms
        self.lamp_max_s = self.page_app.lamp_max_s
        if (timing := self.page_app.timing) is not None:
            self._worker.held_release_ms = timing.held_release
            self._worker.tap_release_ms = timing.tap_release
            self.query_spacing_ms = timing.query
            self.alarm_spacing_ms = timing.alarm
            self.aroma_spacing_ms = timing.aroma
        # What the bed once said it has. Kept over reconnects, unlike the sibling settings.
        self._offers: set[str] = set()
        self._self_test_parts: dict[str, str] = {}
        self._self_test_buffer = b""
        # Until the bed took the stop frame. A lost link does not end the test.
        self._self_test_running = False
        self._timer_minutes: int | None = None
        self._names = {
            control.node: name
            for control in self._controls
            if control.status in (1, 2, 3) and (name := self._key_name(control)) is not None
        }
        timers = {
            int(match[1]) * (60 if match[2] == "hours" else 1): node
            for node, name in self._names.items()
            if (match := _TIMER.fullmatch(name)) is not None
        }
        # One timer key stays a button.
        self._timer_nodes = timers if len(timers) > 1 else {}
        self._drawn = self._drawn_keys()
        self._light_keys = self._find_light_keys()

    # ------------------------------------------------------------------- names

    @staticmethod
    def _long_only(control: Control) -> bool:
        """Whether only a long press of the key does something."""
        return control.status == 3 and (
            control.short is None
            and control.short_old is None
            # What a tap of the music lock key does is unknown.
            or control.short == f"{MUSIC_LOCK_CODE:02X}"
        )

    def _key_code(self, control: Control) -> int | None:
        if self._long_only(control):
            return _code(control.long)
        return _code(control.short or control.short_old)

    def _key_name(self, control: Control) -> str | None:
        if control.tag in ("51", "52"):
            # U3RM's arrows move motor 3, 4 or 5, whichever its last preset picked.
            return "Selected motor up" if control.tag == "51" else "Selected motor down"
        code = self._key_code(control)
        if control.node == VOICE_NODE + profile.VOICE_STOP:
            return "Motor and massage off"
        name = self.page_app.key_name(self.layout, control.node, code)
        if name is not None and code in SAVES:
            # A tap that saves says so, whatever its picture shows.
            return _save_name(name)
        return name

    def _control_label(self, button: Control) -> str:
        return self._names.get(button.node) or super()._control_label(button)

    def _nordic_label(self, button: Control) -> str | None:
        """A key shows one picture, whichever code the connection takes."""
        return None

    @property
    def key_names(self) -> KeyNames | None:
        # The keys have their names already; the fans take their icon.
        return key_names(self.layout)

    @property
    def has_dynamic_buttons(self) -> bool:
        return False

    # -------------------------------------------------------------------- keys

    def _tick_ms(self, name: str | None, wire: Wire) -> int:
        if (timing := self.page_app.timing) is not None:
            return timing.tick
        upper = (name or "").strip().upper()
        if wire == "RAW" and upper.startswith("6BRM"):
            return self.app_profile.raw_6brm_poll_ms
        return FAST_TICK_MS if upper.startswith(self.page_app.fast_names or ("\0",)) else TICK_MS

    async def press_code(self, code: int) -> None:
        """Press the key that sends ``code``, the way it takes a press."""
        control = next((c for c in self._drawn if self._key_code(c) == code), None)
        if control is None:
            raise invalid("richmat_classic_control")
        await self.execute_action(control.node, long=self._long_only(control))

    def _drawn_keys(self) -> list[Control]:
        """The remote's keys that send something, without a Hold mode key's Save twin."""
        return [
            control
            for control in self._controls
            if control.node in self._names
            and (control.visibility == "visible" or control.hold_affected)
            and not (control.hold_affected and control.view_id.endswith("Long"))
            and transition(
                control, self.layout, "FRAMED", self._selection, "DOWN", app=self.app
            ).local
            is None
        ]

    def _button_specs(self, control: Control) -> list[ControllerButtonSpec | None]:
        name, code = self._names[control.node], self._key_code(control)
        key = f"{KEY_PREFIX}{control.node}"
        press = partial(_press, layout=self.layout, node=control.node)
        if self._long_only(control):
            key += "_long"
            press = partial(_press_long, layout=self.layout, node=control.node)
        if code in SAVES or name == "Program":
            guarded: list[ControllerButtonSpec | None] = [
                catalog_button(
                    key,
                    name,
                    _refuse,
                    kind=Kind.SAVE if code in SAVES else Kind.EXTRA,
                    confirmed_press_fn=press,
                    requires_confirmation=True,
                    enforce_confirmation=True,
                    combine_sides=False,
                )
            ]
            if control.status == 3 and control.long and not self._long_only(control):
                # Two remotes save on a tap and go to the position on a long press.
                recall = name.removeprefix("Save ")
                guarded.append(
                    catalog_button(
                        f"{key}_long",
                        recall[0].upper() + recall[1:],
                        partial(_press_long, layout=self.layout, node=control.node),
                        kind=Kind.PRESET,
                    )
                )
            return guarded
        held = control.status == 1 or control.mem_special or control.one_byte_hold
        specs = [
            catalog_button(
                key,
                name,
                press,
                # A remote with a table of its own is told by its names.
                kind=None
                if self.page_app.own_codes(self.layout) is not None
                else Kind.EXTRA
                if code == LOCK
                else _kind(control, name),
                enabled=control.node < VOICE_NODE,
                hold=ControllerHoldSpec(key, release_button_key=RELEASE_KEY)
                if held and self._keeps(control, self._selection)
                else None,
                combine_sides=code != LOCK,
            )
        ]
        if control.hold_affected:
            specs.append(
                catalog_button(
                    f"{key}_hold",
                    f"{name} (hold)",
                    press,
                    kind=Kind.PRESET,
                    hold=ControllerHoldSpec(f"{key}_hold", release_button_key=RELEASE_KEY),
                )
            )
        long = _code(control.long)
        if (
            (control.status != 3 and not control.select_special)
            or long is None
            or self._long_only(control)
        ):
            return specs
        if long in SAVES:
            specs.append(
                save_button(
                    f"{key}_long",
                    _save_name(name),
                    _refuse,
                    confirmed_press_fn=partial(_save, layout=self.layout, node=control.node),
                    requires_confirmation=True,
                    enforce_confirmation=True,
                    combine_sides=False,
                )
            )
        elif long == LOCK:
            # K2RM's Flat key locks the remote when held.
            specs.append(
                catalog_button(
                    f"{key}_long",
                    drawn_name("", 0, long) or name,
                    partial(_press_long, layout=self.layout, node=control.node),
                    kind=Kind.EXTRA,
                    combine_sides=False,
                )
            )
        elif long != code:
            shown = drawn_name("", 0, long) or name
            specs.append(
                catalog_button(
                    f"{key}_long",
                    f"{shown} (long press)",
                    partial(_press_long, layout=self.layout, node=control.node),
                    kind=Kind.LIGHT if long == _LIGHT_OFF else Kind.MASSAGE,
                    enabled=False,
                )
            )
        return specs

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        if self._group_only:
            return ()
        elsewhere = {
            *self._timer_nodes.values(),
            *self._light_keys.values(),
            *(c.node for c in self._drawn if self._key_code(c) in (_SYNC_ON, _SYNC_OFF)),
        }
        specs = [
            spec
            for control in self._drawn
            # A light key can have a long press of its own: off.
            for spec in self._button_specs(control)[1 if control.node in elsewhere else 0 :]
        ]
        if self.layout in profile.FAN_TIMER_LAYOUTS and not self.page_app.genesis:
            specs += [
                catalog_button(
                    f"{KEY_PREFIX}fan_timer_{hours}",
                    name,
                    partial(
                        _request,
                        layout=self.layout,
                        request=p.Request("massage_timer", progress=hours),
                    ),
                    kind=Kind.CLIMATE,
                )
                for hours, name in _FAN_TIMER.items()
            ]
        if self._timer_page:
            specs.append(
                catalog_button(
                    f"{KEY_PREFIX}timer_toggle",
                    "Massage timer on/off",
                    partial(
                        _request,
                        layout=self.layout,
                        request=p.Request("massage_popup", popup="toggle"),
                    ),
                    kind=Kind.MASSAGE,
                )
            )
        motors = {
            f"{KEY_PREFIX}{c.node}"
            for c in self._drawn
            if self._key_code(c) in _MOTORS and self.page_app.own_codes(self.layout) is None
        }
        return tuple(
            # Two motors under one picture, such as split heads, are both main controls.
            replace(spec, entity_registry_enabled_default=True) if spec.key in motors else spec
            for spec in unique_buttons(
                [*specs, *self._colour_light_button, *self._self_test_buttons, RELEASE_BUTTON]
            )
        )

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        codes = {self._key_code(control) for control in self._drawn}
        if self._group_only or not {_SYNC_ON, _SYNC_OFF} <= codes:
            return ()
        return (
            on_off_switch(
                f"{KEY_PREFIX}sync",
                "synchronization",
                partial(_sync, layout=self.layout, code=_SYNC_ON),
                partial(_sync, layout=self.layout, code=_SYNC_OFF),
            ),
        )

    def controller_button_available(self, key: str) -> bool:
        if key.startswith((f"{KEY_PREFIX}fan_timer_", f"{KEY_PREFIX}timer_toggle")):
            return True
        if key.startswith(f"{KEY_PREFIX}self_test_"):
            return "self_test" in self._offers
        if key == COLOUR_LIGHT_KEY:
            return "light" in self._offers
        if key != RELEASE_KEY and self._blocked(
            self._button(control_node(key)), long=key.endswith("_long")
        ):
            return False
        if key.endswith("_long") and self._button(control_node(key)).hold_affected:
            # Saving works in both press modes: by a long press, or by the Save key Hold mode shows.
            return True
        return super().controller_button_available(key)

    def _blocked(self, control: Control, *, long: bool) -> bool:
        """Whether the app has no such code for a one-byte connection."""
        if self._resolved_wire != "RAW":
            return False
        code = _code(control.long) if long else self._key_code(control)
        return code in self.page_app.framed_only(self.layout)

    async def execute_action(
        self, node: int, *, long: bool = False, hold_ms: int | None = None
    ) -> None:
        control = self._button(node)
        if self._blocked(control, long=long or self._selection.armed):
            raise invalid("richmat_classic_control")
        if self.page_app.genesis and self._key_code(control) == _LUMBAR_SAVE:
            await self._save_lumbar()
            return
        wake = self.page_app.one_byte_wake(self.layout)
        if wake is not None and self._resolved_wire == "RAW" and not self._group_only:
            with self._transaction():
                await self.write_command(bytes((wake,)))
        await super().execute_action(node, long=long, hold_ms=hold_ms)
        if (
            self.page_app.genesis
            and self._resolved_wire == "RAW"
            and self._long_only(control)
            and not self._coordinator.cancel_command.is_set()
        ):
            # The maker's other apps end a key without a tap on framed connections only.
            with self._transaction():
                await self._release(self._worker.tap_release_ms, mode=0)

    async def _save_lumbar(self) -> None:
        """Hold the lumbar memory key. The app sends it whole, with an end frame of its own."""
        cancel = self._coordinator.cancel_command
        with self._transaction():
            if cancel.is_set():
                note_frame_skipped()
                return
            self._worker.cancel()
            try:
                await self.write_command(
                    codec.command(_LUMBAR_SAVE),
                    int(self._coordinator.entry.data.get(CONF_MOTOR_PULSE_COUNT, 10)),
                    self._worker.tick_ms,
                )
            finally:
                await settled(self._end_lumbar())

    async def _end_lumbar(self) -> None:
        # The app ends this key with a zero where its other frames have their sum.
        await self._send(codec.command(_LUMBAR_SAVE)[:4] + b"\0")
        await self._release(200, mode=0)

    async def save_position(self, node: int) -> None:
        """Store the current position over the one this key recalls, as the remote does."""
        control = self._button(node)
        if control.mem_special or control.select_special:
            # The MEM key makes the next key save.
            self._selection = replace(self._selection, armed=True)
            try:
                await self.execute_action(node)
            finally:
                self._selection = replace(self._selection, armed=False)
        elif control.hold_affected and self._selection.hold is True:
            save = next(c for c in self._controls if c.view_id == f"{control.view_id}Long")
            await self.execute_action(save.node)
        else:
            await self.execute_action(node, long=True)

    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return True

    async def program_memory(self, memory_num: int) -> None:
        # The remotes save by key; none has a standard memory slot.
        raise NotImplementedError("This remote saves with its own buttons")

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        # Saving asks on its own button, so no choice arms the next press. GVRM's Foot
        # choice makes its keys send nothing, in the app as here.
        kept = {f"{KEY_PREFIX}mode", f"{KEY_PREFIX}hold"}
        return tuple(
            replace(spec, translation_key="richmat_classic_side")
            if spec.key == f"{KEY_PREFIX}mode" and self.layout in profile.SIDE_LAYOUTS
            else spec
            for spec in super().controller_select_specs
            if spec.key in kept
        )

    # ------------------------------------------------------------------- light

    def _find_light_keys(self) -> dict[str, int]:
        """The keys the light entity presses: one that toggles, or separate on and off keys."""
        keys = {
            self._key_code(control): control
            for control in self._drawn
            if control.status != 3 or _code(control.long) == _LIGHT_OFF
        }
        on = keys.get(_LIGHT)
        if on is None:
            return {}
        if (off := keys.get(_LIGHT_OFF)) is not None:
            return {"on": on.node, "off": off.node}
        return {"toggle": on.node}

    @property
    def _light_nodes(self) -> dict[str, int]:
        return {} if self._group_only or self._light_moves_the_bed else self._light_keys

    @property
    def _light_moves_the_bed(self) -> bool:
        return self._resolved_wire == "RAW" and _LIGHT in self.page_app.framed_only(self.layout)

    @property
    def supports_lights(self) -> bool:
        return bool(self._light_nodes)

    @property
    def supports_light_toggle_control(self) -> bool:
        return "toggle" in self._light_nodes

    @property
    def supports_discrete_light_control(self) -> bool:
        return "on" in self._light_nodes

    async def lights_toggle(self) -> None:
        if not self.supports_light_toggle_control:
            raise NotImplementedError("This remote has no light key that toggles")
        await self.execute_action(self._light_nodes["toggle"])

    async def lights_on(self) -> None:
        # One key that toggles goes by the state the bed reports.
        if not self.supports_discrete_light_control:
            await super().lights_on()
        else:
            await self.execute_action(self._light_nodes["on"])

    async def lights_off(self) -> None:
        if not self.supports_discrete_light_control:
            await super().lights_off()
        else:
            await self.execute_action(self._light_nodes["off"])

    # ----------------------------------------------------------- massage timer

    @property
    def _timer_page(self) -> bool:
        """Whether the remote's timer key opens a page of its own."""
        return any(control.tag == "65" for control in self._controls)

    @property
    def supports_massage_timer(self) -> bool:
        return not self._group_only and (self._timer_page or bool(self._timer_nodes))

    @property
    def massage_timer_options(self) -> list[int]:
        if self._timer_page:
            return sorted(_POPUP)
        return sorted(
            minutes
            for minutes, node in self._timer_nodes.items()
            if not self._blocked(self._button(node), long=False)
        )

    @property
    def massage_timer_can_turn_off(self) -> bool:
        return False

    @property
    def _sent_timer_minutes(self) -> int | None:
        return self._timer_minutes

    async def set_massage_timer(self, minutes: int) -> None:
        press: Callable[[], Awaitable[None]]
        if self._timer_page and minutes in _POPUP:
            request = p.Request("massage_popup", popup=_POPUP[minutes])
            press = partial(self.execute_request, request)
        elif minutes in self._timer_nodes:
            press = partial(self.execute_action, self._timer_nodes[minutes])
        else:
            raise invalid("homezone_massage_timer")
        session = self._session

        def remember(delivery: Delivery) -> None:
            if self._session is session and delivery is not Delivery.NONE:
                self._timer_minutes = minutes if delivery is Delivery.SENT else None

        with (
            self.sent_state(
                MASSAGE_TIMER_MINUTES(minutes), is_current=lambda: self._session is session
            ),
            delivered(remember),
        ):
            await press()

    def on_disconnect(self) -> None:
        self._timer_minutes = None
        self._self_test_parts, self._self_test_buffer = {}, b""
        super().on_disconnect()
        if "self_test" in self._offers:
            self.forward_controller_state_updates(SELF_TEST(None), SELF_TEST_PARTS({}))

    def _forget_choices(self) -> None:
        self._selection = replace(self._selection, armed=False)

    # Home Assistant releases the link between commands. The side or mode, the press
    # mode and U3RM's motor are the remote's own, so they stay as the user left them.
    @property
    def persisted_app_state(self) -> Mapping[str, object]:
        return {
            **super().persisted_app_state,
            "mode": self._mode,
            "selection": {
                "press_flag": self._selection.press_flag,
                "head": self._selection.head,
                "hold": self._selection.hold,
            },
            **({"offers": sorted(self._offers)} if self._offers else {}),
            **({"self_test_running": True} if self._self_test_running else {}),
        }

    def restore_persisted_app_state(self, state: Mapping[str, object]) -> None:
        super().restore_persisted_app_state(state)
        mode, kept = state.get("mode", 0), state.get("selection", {})
        if type(mode) is not int or mode not in self._model.modes or not isinstance(kept, Mapping):
            raise ValueError("Invalid saved app selection")
        flag, head, hold = kept.get("press_flag", "53"), kept.get("head", True), kept.get("hold")
        if flag not in ("53", "54", "55") or type(head) is not bool or type(hold) not in (bool, type(None)):
            raise ValueError("Invalid saved app selection")
        offers = state.get("offers", [])
        if not isinstance(offers, list) or not set(offers) <= {"light", "self_test"}:
            raise ValueError("Invalid saved app selection")
        self._offers = set(offers)
        self._self_test_running = state.get("self_test_running") is True
        self._mode = mode
        self._selection = replace(self._selection, press_flag=flag, head=head, hold=hold)
        self._publish()

    # ----------------------------------------------------------------- session

    def _bed_transport(self, client: BleakClient) -> Transport:
        if not self.page_app.first_service:
            return super()._bed_transport(client)
        return select_first(client, always_framed=self.page_app.always_framed(self.layout))

    def _groups_on(self, session: Transport) -> bool:
        return not self.page_app.first_service and super()._groups_on(session)

    @property
    def stop_keys(self) -> StopKeys | None:
        own = self.page_app.own_codes(self.layout)
        if own is None or self._group_only:
            return super().stop_keys
        return stop_keys(own, sends_all_off=False, remote=self.layout, one_byte=True)

    async def _write_stop_key(self, code: int) -> None:
        if self._resolved_wire == "RAW" and (wake := self.page_app.one_byte_wake(self.layout)):
            await self._send(bytes((wake,)))
        await super()._write_stop_key(code)

    async def _repeat_stop_key(self, code: int) -> None:
        await super()._write_stop_key(code)

    # ------------------------------------------------------------ colour light

    @property
    def _colour_light_button(self) -> tuple[ControllerButtonSpec | None, ...]:
        """The key of Genesis Control's colour page, where the remote has none for it."""
        if not self.page_app.genesis or _LIGHT_OFF in self._drawn_codes:
            return ()
        return (
            catalog_button(
                COLOUR_LIGHT_KEY,
                "Colour light on/off",
                _colour_light,
                kind=Kind.LIGHT,
                enabled=False,
            ),
        )

    @property
    def _drawn_codes(self) -> set[int | None]:
        return {code for c in self._drawn for code in (self._key_code(c), _code(c.long))}

    async def toggle_colour_light(self) -> None:
        if "light" not in self._offers:
            raise invalid("richmat_classic_control")
        with self._transaction() as session:
            try:
                await self.write_command(control(bytes((_LIGHT_OFF,)), session.wire))
            finally:
                await self._release(self._worker.tap_release_ms, mode=0)

    # --------------------------------------------------------------- self test

    @property
    def _self_test_buttons(self) -> tuple[ControllerButtonSpec, ...]:
        if not self.page_app.self_test:
            return ()
        return (
            ControllerButtonSpec(
                f"{KEY_PREFIX}self_test_start",
                "Start component check",
                _refuse,
                translation_key="richmat_mh_start_detection",
                confirmed_press_fn=partial(_self_test, start=True),
                requires_confirmation=True,
                enforce_confirmation=True,
                combine_sides=False,
                diagnostic=True,
                entity_registry_enabled_default=False,
                card=CARD_HIDDEN,
            ),
            ControllerButtonSpec(
                f"{KEY_PREFIX}self_test_stop",
                "Stop component check",
                partial(_self_test, start=False),
                translation_key="richmat_mh_stop_detection",
                diagnostic=True,
                entity_registry_enabled_default=False,
                card=CARD_HIDDEN,
            ),
        )

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        specs = super().controller_state_sensor_specs
        if not self.page_app.self_test:
            return specs
        return (
            *specs,
            ControllerStateSensorSpec(
                "richmat_page_self_test",
                "richmat_mh_detection",
                SELF_TEST,
                "mdi:stethoscope",
                attribute_keys=(SELF_TEST_PARTS,),
            ),
        )

    async def run_self_test(self, *, start: bool) -> None:
        if "self_test" not in self._offers:
            raise invalid("richmat_classic_control")
        before = self._self_test_running, self._self_test_parts
        failed_write = False

        def remember(delivery: Delivery) -> None:
            if delivery is Delivery.SENT:
                self._self_test_running = start
            elif start and delivery is Delivery.NONE and not failed_write:
                # Held back. A write that failed may still have reached the bed.
                self._self_test_running, self._self_test_parts = before
            self._publish_self_test()

        with self._transaction(), delivered(remember):
            if start:
                # Stop reaches a test that starts while its frame is on its way.
                self._self_test_running, self._self_test_parts = True, {}
            try:
                await self.write_command(SELF_TEST_START if start else SELF_TEST_STOP)
            except Exception:
                failed_write = True
                raise

    @ends_position
    async def stop_all(self) -> None:
        try:
            if self._self_test_running:
                await self.write_command(SELF_TEST_STOP, cancel_event=asyncio.Event())
                self._self_test_running = False
                self._publish_self_test()
        finally:
            await super().stop_all()

    def _publish_self_test(self) -> None:
        state = "running" if self._self_test_running else "stopped"
        self.forward_controller_state_updates(
            SELF_TEST(state), SELF_TEST_PARTS(dict(self._self_test_parts))
        )

    def _notification(
        self, session: Transport, _sender: BleakGATTCharacteristic, data: bytearray, /
    ) -> None:
        super()._notification(session, _sender, data)
        if self._session is not session or not self.page_app.genesis:
            return
        if data == LAMP_QUERY:
            # Some beds confirm their light by repeating the question.
            self._receive.light_capable = True
        if self._receive.light_capable and "light" not in self._offers:
            self._offers.add("light")
            self._publish()
        for byte in data:
            # The app starts over at every 6E and looks at whole reports only.
            self._self_test_buffer = (
                b"\x6e" if byte == 0x6E else (self._self_test_buffer + bytes((byte,)))[:9]
            )
            report = self._self_test_buffer
            if report[:2] == b"\x6e\x21" and len(report) == 8:
                self._offers.add("self_test")
                self._publish_self_test()
            elif (
                report[:2] == b"\x6e\x22"
                and len(report) == 5
                and "self_test" in self._offers
                and (part := _PARTS.get(report[2])) is not None
                and (state := _PART_STATES.get(report[3])) is not None
            ):
                self._self_test_parts[part] = state
                self._publish_self_test()

    # ---------------------------------------------------------------- settings

    @property
    def alarm_capability(self) -> AlarmCapability | None:
        capability = super().alarm_capability
        if capability is None:
            return None
        offered = self._alarm_actions().values()
        zones = capability.massage_zones
        if self.page_app.one_alarm_action and 0x5D not in offered:
            zones = tuple(zone for zone in zones if zone != "both")
        return replace(
            capability,
            wake_actions=(
                *capability.wake_actions,
                *(name for code, name in _MORE_WAKES.items() if code in offered),
            ),
            massage_zones=zones,
        )

    def _alarm_request(self, alarm: AlarmRequest) -> p.Request:
        code = next((c for c, name in _MORE_WAKES.items() if name == alarm.wake_action), None)
        if not alarm.enabled or code is None:
            return super()._alarm_request(alarm)
        key = next((key for key, value in self._alarm_actions().items() if value == code), None)
        if key is None or alarm.massage:
            # The app has no code for these together with a massage.
            raise invalid("richmat_classic_control")
        return p.Request(
            "alarm", actions=(key,), when=time(alarm.hour, alarm.minute), native_alarm=alarm
        )

    def _alarm_actions(self) -> dict[str, int]:
        codes = self.page_app.alarms(self.layout)
        actions = (
            super()._alarm_actions()
            if codes is None
            else {f"alarm_{code:02x}": code for code in codes}
        )
        return {k: code for k, code in actions.items() if code not in self.page_app.ignored_alarms}

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        specs = super().controller_number_specs
        if self.lamp_max_s == 300:
            return specs
        return tuple(
            replace(
                spec,
                native_max_value=self.lamp_max_s,
                native_step=60 if self.page_app.lamp_minutes else 1,
            )
            if spec.key == LAMP_TIMEOUT
            else spec
            for spec in specs
        )

    def _lamp_frame(self, seconds: int) -> bytes:
        if self.page_app.lamp_stays_on and not seconds:
            return codec.light_timer(0xFF, 0xFF)
        return super()._lamp_frame(seconds)

    async def execute_request(self, request: p.Request) -> None:
        await super().execute_request(request)
        if request.operation == "query" and self.page_app.self_test:
            await self.write_command(SELF_TEST_QUERY)

    def validate_request(self, request: p.Request, *, live: bool = True) -> None:
        if self.page_app.genesis and request.operation in ("massage_timer", "massage_popup"):
            # Its timer keys are buttons, or the massage timer choice.
            raise invalid("richmat_classic_control")
        super().validate_request(request, live=live)
        if (
            request.operation == "lamp_timeout"
            and self.page_app.lamp_minutes
            and request.seconds is not None
            and request.seconds % 60
        ):
            raise invalid("value_out_of_range", min=0, max=self.lamp_max_s, step=60)
        if request.operation == "alarm":
            codes = {self._alarm_actions()[action] for action in request.actions}
            if (self.page_app.one_alarm_action and len(codes) > 1) or (
                codes & self.page_app.single_alarms and codes & set(p.MASSAGE)
            ):
                # The build has no way to set these together.
                raise invalid("homezone_alarm_combination")

    def validate_group_request(self) -> None:
        if not self.page_app.groups:
            raise invalid("richmat_classic_control")
        super().validate_group_request()
