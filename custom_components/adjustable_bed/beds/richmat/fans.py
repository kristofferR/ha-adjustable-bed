"""How the massage controls of a Richmat fan remote read: as its fans.

The remote decides what these codes run, not the app, so every app that offers
one of the ``FAN_KEYS`` remotes takes its names from here. Only what a person
sees changes: the released entities keep their keys, types, defaults and frames.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from functools import cache
from typing import Final

from ...card import CARD_CLIMATE
from ..catalog_buttons import CLIMATE_KEY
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
# The timer codes by the minutes most apps give them, and what a remote prints on its keys.
_TIMERS: Final[Mapping[int, int]] = {10: 0x5F, 20: 0x63, 30: 0x61}
_PRINTED: Final[Mapping[str, int]] = {
    "Fan timer 2 hours": 120, "Fan timer 3 hours": 180, "Fan timer 5 hours": 300,
}


def _icon(name: str) -> str:
    if name.startswith("Fan timer"):
        return "mdi:fan-clock"
    return "mdi:fan-off" if name == "Fan off" else "mdi:fan"


# One object per remote (``fan_remote``), compared by identity.
@dataclass(frozen=True, slots=True, eq=False)
class FanRemote:
    """One remote's fan keys, by code."""

    names: Mapping[int, str]

    def shared_button(self, key: str) -> tuple[str, str] | None:
        """The name and icon of a shared massage button that sends one of the fan keys."""
        name = self.names.get(_CODES.get(key, -1))
        return None if name is None else (name, _icon(name))

    def button(self, spec: ControllerButtonSpec) -> ControllerButtonSpec:
        """Show an app's button as the fan key it presses; any other button is unchanged."""
        label = (spec.translation_placeholders or {}).get("action", "")
        code = _CODES.get(spec.translation_key or "", _CODES.get(label, -1))
        if spec.translation_key == "massage_all_toggle":
            # Some apps call the off key "Start/Stop".
            code = 0x5E
        name = self.names.get(code)
        if name is None:
            if "fan" not in label.lower().split():
                return spec
            # The app itself calls this one a fan.
            name = label
        return replace(
            spec,
            name=name,
            icon=_icon(name),
            translation_key=CLIMATE_KEY,
            translation_placeholders={"action": name},
            card=CARD_CLIMATE,
        )

    def printed_minutes(self, minutes: int) -> int:
        """The time the remote prints on the timer key an app calls ``minutes``."""
        name = self.names.get(_TIMERS.get(minutes, -1), "")
        return _PRINTED.get(name, minutes)


@cache
def fan_remote(code: str | None) -> FanRemote | None:
    """The fan keys of the Richmat remote ``code``, or None for a remote without fans."""
    names = FAN_KEYS.get(code.upper()) if code else None
    return None if names is None else FanRemote(names)
