"""How the keys of a Richmat remote read where the released names say something else.

The remote decides what its keys do, not the app or the code alone. Two tables hold the
names: ``FAN_KEYS`` for the remotes that run fans with massage codes, in every app, and
``CORRECTED`` for single keys, whole in the apps that draw their pages as pictures and less
``PICTURES_ONLY`` in the apps that use words of their own. Only what a person sees changes:
the released entities keep their keys, types, defaults and frames.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass, replace
from functools import cache
from typing import Any, Final, NamedTuple

from ...card import CARD_CLIMATE, CardPlacement, CardRole, motor_card
from ...profiles.richmat import RICHMAT_CODES, RICHMAT_MEMORY
from ...profiles.richmat_drawn_names import CODE_NAMES, corrected_names, motor_names
from ..catalog_buttons import CLIMATE_KEY, EXTRA_KEY, Kind, classify
from ..entity_specs import ControllerButtonSpec, MotorControlSpec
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
# The code a shared preset button sends, unless its controller names another.
_PRESETS: Final[Mapping[str, int]] = {
    "preset_flat": RICHMAT_CODES["flat"], "preset_zero_g": RICHMAT_CODES["zero_g"],
    "preset_anti_snore": RICHMAT_CODES["anti_snore"], "preset_tv": RICHMAT_CODES["tv"],
    "preset_lounge": RICHMAT_CODES["lounge"],
    **{f"preset_memory_{slot}": recall for slot, (recall, _save) in enumerate(RICHMAT_MEMORY, 1)},
    **{f"program_memory_{slot}": save for slot, (_recall, save) in enumerate(RICHMAT_MEMORY, 1)},
}
# The timer codes by the minutes most apps give them.
_TIMERS: Final[Mapping[int, int]] = {10: 0x5F, 20: 0x63, 30: 0x61}
_PRINTED: Final = re.compile(r"(?:Fan|Massage) timer (\d+) (minutes|hours)")
# The code that stores each position, by the code that recalls it.
_SAVES: Final[Mapping[int, int]] = {
    0x2E: 0x2B, 0x2F: 0x2C, 0x30: 0x2D, 0x45: 0x66, 0x46: 0x69, 0x58: 0x64, 0x59: 0x65, 0x6B: 0x6A,
    0x91: 0x92, 0xF6: 0xF7,
}
_RECALLS: Final[Mapping[int, int]] = {save: recall for recall, save in _SAVES.items()}
_MOTORS: Final = frozenset({*range(0x24, 0x28), 0x29, 0x2A, *range(0x3F, 0x43), 0x96, 0x97})
# Keys that switch how the remote or the bed works, or stop it.
_EXTRAS: Final = frozenset({
    "Aroma", "Hold mode", "Program", "Release mode", "Stop", "Stop or lock", "Synced bed operation",
})
# One motor. A sofa key that moves two parts in opposite directions stays a tile of its own.
_MOTOR: Final = re.compile(r"(?P<part>(?!.* and ).+) (?P<way>up|down)(?P<second> 2)?")
# The cover of each part.
_COVERS: Final[Mapping[str, str]] = {
    "Head": "head", "Head 2": "lp_control_second_head", "Left head": "left_head",
    "Right head": "right_head", "Foot": "feet", "Left foot": "left_feet",
    "Right foot": "right_feet", "Motor 3": "motor_3", "Whole bed": "all_motors",
    "Pillow": "pillow", "Pillow 2": "dorsal_second_pillow", "Lumbar": "lumbar",
    "Lumbar 2": "richmat_mh_lumbar_2", "Tilt": "tilt", "Tilt head end": "head_end_tilt",
    "Tilt foot end": "foot_end_tilt", "Neck": "neck", "Back": "back", "Seat": "seat",
    "Lower leg": "lower_legs",
}
# RMControl lists a motor of some remotes twice.
_SECOND: Final[Mapping[str, str]] = {
    "feet": "feet_2", "pillow": "dorsal_second_pillow", "lumbar": "richmat_mh_lumbar_2",
    "tilt": "richmat_app_tilt2",
}
# A cover takes the icon of its part. These name none.
_ICONS: Final[Mapping[str, str]] = {
    "all_motors": "mdi:bed-outline", "feet_2": "mdi:foot-print", "motor_3": "mdi:bed-outline",
    "richmat_app_tilt2": "mdi:angle-acute", "seat": "mdi:seat",
}
# The motors that some apps rightly call something else than the picture says.
_SAME_MOTOR: Final = frozenset({
    ("legs", "feet"), ("pillow", "tilt"), ("pillow", "neck"),
})
# The words some apps have for what the picture shows.
_SAME: Final = frozenset({
    ("press and release", "release mode"), ("press and hold", "hold mode"),
    ("relieving stress", "soothing"), ("stress relief", "soothing"),
    ("massage 30 minute timer", "massage timer 30 minutes"),
    # RMControl's second off key on ONRM and R2RM.
    ("massage mode all off 2", "massage off"),
    ("head down", "head down, one touch"), ("foot down", "foot down, one touch"),
    # The pillow end tilts.
    ("pillow up", "tilt up"), ("pillow down", "tilt down"),
})
_GESTURE: Final = re.compile(r" \((?:hold|short press)\)$")
_SIDE: Final = re.compile(r"\b(?:left|right)\b", re.IGNORECASE)


class Look(NamedTuple):
    """What a button shows: its name, shared shape and place, and an icon of its own if any."""

    name: str
    translation_key: str
    placeholders: Mapping[str, str] | None
    card: CardPlacement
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
        else Kind.MOTOR if code in _MOTORS or name in ("Head up", "Head down", "Back up")
        else None if "assage" in name
        else Kind.MEMORY if re.fullmatch(r"Memory \d", name)
        else Kind.PRESET
    )
    control = classify(name, kind=kind)
    if control is None:
        return None
    card = control.card
    if (
        kind is Kind.MOTOR
        and control.translation_key == EXTRA_KEY
        and (motor := _MOTOR.fullmatch(name)) is not None
    ):
        # A part without a shared name, such as one of two heads, gets a row of its own.
        card = motor_card(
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
    # The shared preset buttons that send another code than usual.
    presets: Mapping[str, int | None]
    # Whether these name an app with words of its own.
    words: bool = False

    def _shown(self, code: int) -> Look | None:
        name = self.names.get(code)
        recall = self.names.get(_RECALLS.get(code, -1))
        if name is None and recall is not None and recall not in _EXTRAS:
            # The save of a renamed position.
            name = f"Save {recall if recall[:2].isupper() else recall[0].lower() + recall[1:]}"
        # FIRM and FRRM save on a tap and go to the position on a long press.
        if name is None and (save := self.names.get(_SAVES.get(code, -1))) is not None:
            name = save.removeprefix("Save ").capitalize()
        if name is None:
            return None
        return _fan(name) if self.fans and code not in _MOTORS else _look(code, name)

    def shared_button(self, key: str) -> Look | None:
        """How a shared button reads that sends one of the corrected keys."""
        code = self.presets.get(key, _PRESETS.get(key, _CODES.get(key)))
        return None if code is None else self._shown(code)

    def motors(self, specs: tuple[MotorControlSpec, ...]) -> tuple[MotorControlSpec, ...]:
        """Show each motor as the part its two keys move."""
        shown: list[MotorControlSpec] = []
        kept = {
            spec.translation_key for spec in specs
            if self._motor(spec).translation_key == spec.translation_key
        }
        for spec in specs:
            motor = self._motor(spec)
            second = _SECOND.get(motor.translation_key or "")
            if second and any(m.translation_key == motor.translation_key for m in shown):
                motor = replace(motor, translation_key=second, icon=_ICONS.get(second))
            elif second is None and motor.translation_key in kept - {spec.translation_key}:
                motor = spec  # The app has this name for another motor already.
            shown.append(motor)
        return tuple(shown)

    def _motor(self, spec: MotorControlSpec) -> MotorControlSpec:
        if spec.key_codes is None:
            return spec
        up, down = (_MOTOR.fullmatch(self.names.get(code, "")) for code in spec.key_codes)
        if up is None or down is None or up["way"] == down["way"]:
            return spec
        part, other = (match["part"] + (match["second"] or "") for match in (up, down))
        shown = _COVERS.get(part)
        if part != other or shown is None or (spec.translation_key, shown) in _SAME_MOTOR:
            return spec
        return replace(
            spec, translation_key=shown, translation_placeholders=None, icon=_ICONS.get(shown)
        )

    def button(self, spec: ControllerButtonSpec) -> ControllerButtonSpec:
        """Show an app's button as the key it presses; any other button is unchanged."""
        label = (spec.translation_placeholders or {}).get("action", "")
        code = spec.key_code
        if (
            code is None and spec.save_preset_slot is not None
            and spec.key == f"program_memory_{spec.save_preset_slot}"
        ):
            # A confirmed replacement still saves the preset printed on the remote.
            code = self.presets.get(spec.key, _PRESETS.get(spec.key))
        if code is None:
            # Some apps call the off key "Start/Stop".
            off = spec.translation_key == "massage_all_toggle"
            code = 0x5E if off else _CODES.get(spec.translation_key or "", _CODES.get(label, -1))
        # The app itself calls this one a fan.
        named = self.fans and "fan" in label.lower().split()
        look = _fan(label) if named else self._shown(code)
        # A shared preset shows its usual name, whatever the app's label says.
        usual = CODE_NAMES.get(_PRESETS.get(spec.translation_key or "", -1))
        name = usual or spec.name
        if look is None or not self.fans and (
            # It says so already, for one side of the bed.
            (said := _SIDE.sub("", name).strip().lower()) == (drawn := look.name.lower())
            or said.startswith("save ") and said.removesuffix(" position") == drawn
            or self.words and (said.removeprefix("save "), drawn.removeprefix("save ")) in _SAME
            # The timer's off key can send the code of its first time.
            or "timer" in look.name and "off" in said
        ):
            return spec
        if gesture := _GESTURE.search(spec.name):
            shape = look.translation_key if "action" in (look.placeholders or {}) else EXTRA_KEY
            look = look._replace(
                translation_key=shape, placeholders={"action": look.name + gesture[0]}
            )
        changes: dict[str, Any] = {} if look.icon is None else {"icon": look.icon}
        return replace(
            spec,
            name=look.name,
            translation_key=look.translation_key,
            translation_placeholders=look.placeholders,
            card=spec.card if gesture else look.card,  # An extra key of a motor gets no row.
            **changes,
        )

    def printed_minutes(self, offered: Collection[int]) -> dict[int, int]:
        """The time the remote prints on each timer key, by the minutes an app calls it.

        It is 0 for a key that is the remote's Massage off.
        An app can offer the usual 30 minute key on a remote that prints 30 on another
        one. That other key then keeps the app's time, since two choices need two names.
        """
        times = dict.fromkeys(offered, 0)
        for minutes in times:
            name = self.names.get(_TIMERS.get(minutes, -1), "")
            printed = _PRINTED.fullmatch(name)
            times[minutes] = (
                0 if name == "Massage off"
                else minutes if printed is None
                else int(printed[1]) * (60 if printed[2] == "hours" else 1)
            )
        return {
            minutes: minutes if time in offered and times[time] == time else time
            for minutes, time in times.items()
        }


@cache
def key_names(
    remote: str | None,
    *,
    drawn: bool = False,
    words: bool = False,
    flat: bool = False,
    presets: tuple[tuple[str, int | None], ...] = (),
) -> KeyNames | None:
    """The corrected names of a Richmat remote's keys, or None when it has none.

    ``drawn`` is for the apps that draw their pages as pictures, ``words`` for those that
    list the same remotes in words of their own. ``flat`` says that the app also offers the
    usual Flat key, so that another flat key gets a number. ``presets`` are the codes of the shared
    preset buttons that send another key than usual.
    """
    code = remote.upper() if remote else ""
    if (fans := FAN_KEYS.get(code)) is not None:
        return KeyNames(fans | (motor_names(code) if words else {}), fans=True, presets={})
    names = corrected_names(code, words=words) if drawn or words else {}
    if flat and 0x31 not in names:
        names = {key: "Flat 2" if name == "Flat" else name for key, name in names.items()}
    return KeyNames(names, fans=False, presets=dict(presets), words=words) if names else None
