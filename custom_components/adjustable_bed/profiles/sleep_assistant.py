"""Typed local selections for Sleep Assistant 2.5.5, hardware unverified.

A series from the app's own catalog sets the remote's keys and the bed's lift
timing; Other takes the user's selections. Empty selections promise only the
app's unconditional head/feet and flat/Zero G.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Final

from ..execution import STREAM_HOLD, ExecutionCapabilities
from . import sleep_assistant_series as catalog

MODEL_KEYS: Final = {
    "o1": "Anti-snore",
    "o2": "Memory",
    "o3": "Relax",
    "o4": "TV",
    "o5": "One-button sleep",
}
MASSAGE_KEYS: Final = {
    "m1": "Massage timer",
    "m2": "Combined massage",
    "m3": "Head massage increase/decrease",
    "m4": "Feet massage increase/decrease",
    "m5": "Cycle head massage",
    "m6": "Cycle feet massage",
    "m7": "Tilt",
    "m8": "Lumbar",
}
WORDS: Final = {
    "head_up": 1,
    "head_down": 2,
    "feet_up": 4,
    "feet_down": 8,
    "tilt_up": 16,
    "tilt_down": 32,
    "lumbar_up": 64,
    "lumbar_down": 128,
    "zero_gravity": 4096,
    "flat": 134217728,
    "anti_snore_preset": 32768,
    "memory": 65536,
    "relax": 8192,
    "tv": 16384,
    "one_button_sleep": 1073741824,
    "massage_all": 256,
    "massage_timer_cycle": 512,
    "massage_feet_up": 1024,
    "massage_head_up": 2048,
    "massage_head_down": 8388608,
    "massage_feet_down": 16777216,
    "light_toggle": 131072,
    "stop": 0,
}
PRESET_ACTIONS: Final = dict(
    zip(MODEL_KEYS, ("anti_snore_preset", "memory", "relax", "tv", "one_button_sleep"), strict=True)
)
CONF_SLEEP_ASSISTANT_PRESETS: Final = "sleep_assistant_presets"
CONF_SLEEP_ASSISTANT_CONTROLS: Final = "sleep_assistant_controls"
CONF_SLEEP_ASSISTANT_LIGHTING: Final = "sleep_assistant_lighting"
CONF_SLEEP_ASSISTANT_PARAMETERS: Final = "sleep_assistant_parameters"
CONF_SLEEP_ASSISTANT_IDENTITY: Final = "sleep_assistant_identity"
CONF_SLEEP_ASSISTANT_SERIES: Final = "sleep_assistant_series"
OTHER_SERIES: Final = "custom"

# Name, preset keys in order, massage keys, light, lift/down time and speed.
type Series = tuple[str, tuple[str, ...], tuple[str, ...], bool, tuple[int, int, int, int]]
# Level, intensity, package, period, movement.
type AntiSnoreLevel = tuple[int, int, int, int, int]


@dataclass(frozen=True, slots=True)
class SeriesCatalog:
    """An app's own series and anti-snore levels, and the series names that pick a light."""

    rows: tuple[Series, ...]
    anti_snore: tuple[AntiSnoreLevel, ...]
    lighting: Mapping[str, str] = field(default_factory=dict)

    def choices(self) -> dict[str, str]:
        return {
            **{row[0]: row[0] for row in self.rows},
            OTHER_SERIES: "Other (choose its controls)",
        }

    def chosen(self, data: Mapping[str, object]) -> Series | None:
        name = data.get(CONF_SLEEP_ASSISTANT_SERIES, OTHER_SERIES)
        if name == OTHER_SERIES:
            return None
        for row in self.rows:
            if row[0] == name:
                return row
        raise ValueError("Choose a listed bed series")


# The app compares the chosen series' name to pick the Sleep8 palette or 4193 RGB.
SERIES: Final = SeriesCatalog(
    catalog.SLEEP_ASSIST,
    catalog.SLEEP_ASSIST_ANTI_SNORE,
    {"Sleep8 RGB": "sleep8", "4193 RGB": "4193"},
)


def discovered(name: str) -> bool:
    return name.startswith("KSBT") and len(name) == 13


def visible_presets(tokens: tuple[str, ...], hw218: bool) -> tuple[str, ...]:
    """Mirror group/order admission, including the first-horizontal-slot quirk."""
    four = all(key in tokens for key in ("o1", "o2", "o3", "o4"))
    if not any(key in tokens for key in ("o1", "o2", "o3", "o4")):
        return ()
    slots = list(dict.fromkeys(tokens))[:4]
    if four:
        return tuple(slots)  # o5 changes first_h, outside the vertical group.
    hide_first = "o5" in slots and not hw218
    visible = slots[:3]
    return tuple(visible[1:] if hide_first else visible)


@dataclass(frozen=True, slots=True)
class SleepAssistantProfile:
    key: str = "sleep_assistant"
    execution: ExecutionCapabilities = STREAM_HOLD
    presets: tuple[str, ...] = ()
    controls: frozenset[str] = frozenset()
    lighting: str = "none"
    light: bool = False
    identity: str | None = None
    # Only supplied per-selected-model values. No app-auth/account fields.
    calibration: tuple[int, int, int, int] | None = None
    gain: int | None = None
    out_of_bed: tuple[str, str] | None = None
    anti_snore: tuple[int, int, int, int, int] | None = None
    anti_snore_levels: tuple[tuple[int, int, int, int, int], ...] = ()
    series: str | None = None


def selected(data: Mapping[str, object], series: SeriesCatalog = SERIES) -> SleepAssistantProfile:
    import json

    row = series.chosen(data)
    if row is not None:
        # The series replaces the selections Other would ask for.
        data = {
            **data,
            CONF_SLEEP_ASSISTANT_PRESETS: list(row[1]),
            CONF_SLEEP_ASSISTANT_CONTROLS: list(row[2]),
            "has_light": row[3],
            CONF_SLEEP_ASSISTANT_LIGHTING: series.lighting.get(row[0], "none"),
        }
    presets, controls = (
        data.get(CONF_SLEEP_ASSISTANT_PRESETS, []),
        data.get(CONF_SLEEP_ASSISTANT_CONTROLS, []),
    )
    if not isinstance(presets, list) or any(p not in MODEL_KEYS for p in presets):
        raise ValueError("Choose supported presets")
    if not isinstance(controls, list) or any(p not in MASSAGE_KEYS for p in controls):
        raise ValueError("Choose supported controls")
    lighting = data.get(CONF_SLEEP_ASSISTANT_LIGHTING, "none")
    if lighting not in ("none", "sleep8", "4193"):
        raise ValueError("Choose a lighting model")
    identity = data.get(CONF_SLEEP_ASSISTANT_IDENTITY, "")
    if (
        not isinstance(identity, str)
        or identity
        and (len(identity) != 8 or not identity.isascii() or not identity.isdecimal())
    ):
        raise ValueError("Use the selected device's eight decimal identity digits")
    text = data.get(CONF_SLEEP_ASSISTANT_PARAMETERS, "")
    if not isinstance(text, str):
        raise ValueError("Selected model settings must be text")
    values = json.loads(text) if text.strip() else {}
    if not isinstance(values, dict) or values.keys() - {
        "calibration",
        "gain",
        "out_of_bed",
        "anti_snore",
        "anti_snore_levels",
    }:
        raise ValueError("Only selected model bed settings are accepted")

    def numbers(key: str, maxima: tuple[int, ...]) -> tuple[int, ...] | None:
        value = values.get(key)
        if value is None:
            return None
        if (
            not isinstance(value, list)
            or len(value) != len(maxima)
            or any(
                type(v) is not int or not 0 <= v <= maximum
                for v, maximum in zip(value, maxima, strict=True)
            )
        ):
            raise ValueError(f"Invalid {key} settings")
        return tuple(value)

    calibration = numbers("calibration", (65535, 255, 65535, 255))
    anti = numbers("anti_snore", (3, 255, 255, 255, 255))
    levels = values.get("anti_snore_levels", [])
    if not isinstance(levels, list):
        raise ValueError("Invalid anti-snore levels")
    known_levels: list[tuple[int, int, int, int, int]] = []
    for level in levels:
        if (
            not isinstance(level, list)
            or len(level) != 5
            or any(
                type(v) is not int or not 0 <= v <= (3 if i == 0 else 255)
                for i, v in enumerate(level)
            )
            or level[0] == 0
        ):
            raise ValueError("Invalid anti-snore level settings")
        known_levels.append((level[0], level[1], level[2], level[3], level[4]))
    if len({level[0] for level in known_levels}) != len(known_levels):
        raise ValueError("Duplicate anti-snore level settings")
    if anti and any(level[0] == anti[0] and level != anti for level in known_levels):
        raise ValueError("Conflicting anti-snore level settings")
    gain = values.get("gain")
    if gain is not None and (type(gain) is not int or not 0 <= gain <= 255):
        raise ValueError("Invalid sensor gain")
    out = values.get("out_of_bed")
    if out is not None and (
        not isinstance(out, list)
        or len(out) != 2
        or any(
            not isinstance(v, str)
            or len(v) != 16
            or any(c not in "0123456789abcdefABCDEF" for c in v)
            for v in out
        )
    ):
        raise ValueError("Invalid out-of-bed settings")
    # A bed's own supplied values win over its series and the app's levels.
    levels = {level[0]: level for level in (*series.anti_snore, *known_levels)}
    return SleepAssistantProfile(
        presets=tuple(presets),
        controls=frozenset(controls),
        lighting=str(lighting),
        light=data.get("has_light") is True,
        identity=identity or None,
        calibration=(calibration[0], calibration[1], calibration[2], calibration[3])
        if calibration
        else row[4]
        if row is not None
        else None,
        gain=gain,
        out_of_bed=(out[0], out[1]) if out else None,
        anti_snore=(anti[0], anti[1], anti[2], anti[3], anti[4]) if anti else None,
        anti_snore_levels=tuple(levels[level] for level in sorted(levels)),
        series=row[0] if row is not None else None,
    )
