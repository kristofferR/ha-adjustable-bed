"""How the keys of a Richmat remote read where the released names say something else.

The remote decides what its keys do, not the app or the code alone. Two tables hold the
names: ``FAN_KEYS`` for the remotes that run fans with massage codes, in every app, and
``CORRECTED`` for single keys, in the apps that draw their pages as pictures. Only what a
person sees changes: the released entities keep their keys, types, defaults and frames.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, replace
from functools import cache
from typing import Any, Final, NamedTuple

from ...card import CARD_CLIMATE, CardPlacement, CardRole, motor_card
from ...profiles.richmat_drawn_names import corrected_names
from ..catalog_buttons import CLIMATE_KEY, EXTRA_KEY, Kind, classify
from ..entity_specs import ControllerButtonSpec
from .labels import FAN_KEYS

# The code behind a massage control, by its shared description or the label its app gives it.
_CODES: Final[Mapping[str, int]] = {
    control: code
    for code, controls in {
        0x39: ("Wave massage",),
        0x48: ("massage_mode_step", "Change massage mode"),
        0x49: ("Massage wave 1", "Massage mode wave mode 1", "Wave massage forward"),
        0x4A: ("Massage wave 2", "Massage mode wave mode 2", "Wave massage reverse"),
        0x4C: (
            "massage_head_up", "massage_head_toggle", "Massage 1 intensity up", "Cycle head massage",
        ),
        0x4E: (
            "massage_foot_up", "massage_foot_toggle", "Massage 2 intensity up", "Cycle foot massage",
        ),
        0x5E: (
            "massage_all_off", "Massage off 3", "Head and foot massage off", "Turn off all massage",
        ),
        0x5F: ("Massage timer 10 minutes",),
        0x63: ("Massage timer 20 minutes",),
        0x61: ("Massage timer 30 minutes",),
        0x8B: ("Massage timer off",),
    }.items()
    for control in controls
}
# The timer codes by the minutes most apps give them.
_TIMERS: Final[Mapping[int, int]] = {10: 0x5F, 20: 0x63, 30: 0x61}
_PRINTED: Final = re.compile(r"(?:Fan|Massage) timer (\d+) (minutes|hours)")
# The code that stores each position, by the code that recalls it.
_SAVES: Final[Mapping[int, int]] = {
    0x2E: 0x2B, 0x2F: 0x2C, 0x30: 0x2D, 0x45: 0x66, 0x46: 0x69, 0x58: 0x64, 0x59: 0x65, 0x6B: 0x6A,
    0xF6: 0xF7,
}
_RECALLS: Final[Mapping[int, int]] = {save: recall for recall, save in _SAVES.items()}
_MOTORS: Final = frozenset({*range(0x24, 0x28), 0x29, 0x2A, *range(0x3F, 0x43), 0x96, 0x97})
# Keys that switch how the remote or the bed works, or stop it.
_EXTRAS: Final = frozenset({
    "Aroma", "Hold mode", "Program", "Release mode", "Stop", "Stop or lock", "Synced bed operation",
})
_MOTOR: Final = re.compile(r"(?P<part>(?!.* and ).+) (?P<way>up|down)(?P<second> 2)?")
# What a label adds to the key's name: a gesture, or the number of a second button for one code.
_GESTURE: Final = re.compile(r" \((?:hold|long press|short press)\)$")
_NUMBER: Final = re.compile(r" \d$")
_SIDE: Final = re.compile(r"\b(?:left|right)\b", re.IGNORECASE)


class Look(NamedTuple):
    """What a button shows: its name, shared shape and place, and an icon of its own if any.

    Without a place it stays where it is.
    """

    name: str
    translation_key: str
    placeholders: Mapping[str, str] | None
    card: CardPlacement | None
    icon: str | None = None


def _fan(name: str) -> Look:
    icon = (
        "mdi:fan-clock" if name.startswith("Fan timer")
        else "mdi:fan-off" if name == "Fan off"
        else "mdi:fan"
    )
    return Look(name, CLIMATE_KEY, {"action": name}, CARD_CLIMATE, icon)


def _look(code: int, name: str) -> Look | None:
    """The shape of a key that shows ``name``, as its own kind of control."""
    kind = (
        Kind.SAVE if name.startswith("Save ")
        else Kind.EXTRA if name in _EXTRAS
        else Kind.MOTOR if code in _MOTORS or name in ("Head up", "Head down")
        else None if "assage" in name
        else Kind.MEMORY if re.fullmatch(r"Memory \d", name)
        else Kind.PRESET
    )
    control = classify(name, kind=kind)
    if control is None:
        return None
    card: CardPlacement | None = control.card
    if kind is Kind.MOTOR and control.translation_key == EXTRA_KEY:
        # A part without a shared name, such as one of two heads, gets a row of its own.
        motor = _MOTOR.fullmatch(name)
        card = motor and motor_card(
            motor["part"].lower().replace(" ", "_") + ("_2" if motor["second"] else ""),
            CardRole(motor["way"]),
        )
    return Look(name, control.translation_key, control.placeholders, card)


# One object per remote and kind of app (``key_names``).
@dataclass(frozen=True, slots=True, eq=False)
class KeyNames:
    """One remote's corrected key names, by code."""

    names: Mapping[int, str]
    fans: bool

    def _shown(self, code: int) -> Look | None:
        name = self.names.get(code)
        if name is None and (recall := self.names.get(_RECALLS.get(code, -1))) is not None:
            # The save of a renamed position.
            name = f"Save {recall if recall[:2].isupper() else recall[0].lower() + recall[1:]}"
        if name is None and (save := self.names.get(_SAVES.get(code, -1))) is not None:
            name = save.removeprefix("Save ").capitalize()
        if name is None:
            return None
        return _fan(name) if self.fans else _look(code, name)

    def shared_button(self, key: str) -> Look | None:
        """How a shared massage button reads that sends one of the corrected keys."""
        return self._shown(_CODES.get(key, -1))

    def button(self, spec: ControllerButtonSpec) -> ControllerButtonSpec:
        """Show an app's button as the key it presses; any other button is unchanged."""
        label = (spec.translation_placeholders or {}).get("action", "")
        code = spec.key_code
        if code is None:
            # Some apps call the off key "Start/Stop".
            off = spec.translation_key == "massage_all_toggle"
            code = 0x5E if off else _CODES.get(spec.translation_key or "", _CODES.get(label, -1))
        look = self._shown(code)
        if look is None and self.fans and "fan" in label.lower().split():
            # The app itself calls this one a fan.
            look = _fan(label)
        if look is None or not self.fans and (
            # It says so already, for one side of the bed.
            _SIDE.sub("", spec.name).strip().lower() == look.name.lower()
            # The timer's off key can send the code of its first time.
            or "timer" in look.name and "off" in spec.name.lower()
        ):
            return spec
        gesture = _GESTURE.search(spec.name)
        if gesture and "long" in gesture[0] and look.name.startswith("Save "):
            # A key that saves on a tap goes to the position on a long press.
            look = _look(code, look.name.removeprefix("Save ").capitalize()) or look
        added = gesture or "timer" in look.name and label != spec.name and _NUMBER.search(label)
        if added:
            shape = look.translation_key if "action" in (look.placeholders or {}) else EXTRA_KEY
            look = look._replace(
                translation_key=shape, placeholders={"action": look.name + added[0]}
            )
        changes: dict[str, Any] = {} if look.icon is None else {"icon": look.icon}
        return replace(
            spec,
            name=look.name,
            translation_key=look.translation_key,
            translation_placeholders=look.placeholders,
            card=look.card or spec.card,
            **changes,
        )

    def printed_minutes(self, minutes: int) -> int:
        """The time the remote prints on the timer key an app calls ``minutes``."""
        printed = _PRINTED.fullmatch(self.names.get(_TIMERS.get(minutes, -1), ""))
        if printed is None:
            return minutes
        return int(printed[1]) * (60 if printed[2] == "hours" else 1)


@cache
def key_names(remote: str | None, *, drawn: bool = False) -> KeyNames | None:
    """The corrected names of a Richmat remote's keys, or None when it has none.

    ``drawn`` is for the apps that draw their pages as pictures: the others name
    their keys in words of their own.
    """
    code = remote.upper() if remote else ""
    if (fans := FAN_KEYS.get(code)) is not None:
        return KeyNames(fans, fans=True)
    names = corrected_names(code) if drawn else {}
    return KeyNames(names, fans=False) if names else None
