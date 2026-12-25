"""Remote layouts and cadence of OrmatekSmartBed 1.0.0 (2)."""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Final

from ..const import BED_TYPE_ORMATEK_SMARTBED, CONF_ORMATEK_SMARTBED_REMOTE_CODE
from ..execution import STREAM_HOLD
from .okin_nframe import Hold, OkinNFrameProfile, Tap
from .okin_wake import MASSAGE_KEYS

REMOTE_CODE: Final = CONF_ORMATEK_SMARTBED_REMOTE_CODE
CODE_ENTRY: Final = "15"
REFRESH_MS: Final = 100
MASSAGE_INTERVAL: Final = 0.2
WAKE_INTERVAL: Final = 0.1
WAKE_SLOTS: Final = 99
MASSAGE_DURATIONS: Final = (10, 20, 30)
MASSAGE_MODES: Final = ("head", "feet", "both", "wave")
WAKE_PRESETS: Final = {
    "zero_g": "Zero Gravity",
    "tv": "TV",
    "anti_snore": "QS",
    "memory_1": "M1",
    "memory_2": "M2",
    "none": "None",
}
_PRESETS: Final = {
    "flat": 0x10000000,
    "zero_g": 0x4000,
    "tv": 0x3000,
    "qs": 0x8000,
    "tilt": 0x90,
    "memory_1": 0x1000,
    "memory_2": 0x2000,
}
_GROUPS: Final = {
    # The app draws the whole bed: level for this one, with its head end up for tflat.
    "extra": ("Bed height", 0x50, 0xA0),
    "midbody": ("Mid-body", 0x50, 0xA0),
    "midbody_single": ("Mid-body", 0x10, 0x20),
    "lumbar": ("Lumbar", 0x10, 0x20),
    "head_foot": ("Head and foot", 0x05, 0x0A),
    "head_tilt": ("Head tilt", 0x50, 0xA0),
    "head_tilt_single": ("Head tilt", 0x40, 0x80),
    "tflat": ("Bed tilt", 0x40, 0x80),
}


@dataclass(frozen=True, slots=True)
class Remote:
    codes: tuple[str, ...]
    groups: tuple[str, ...] = ()
    memory_slots: int = 2
    flat: bool = True
    tilt: bool = False
    light: bool = True
    zero_g: bool = True
    tv: bool = False
    quiet_sleep: bool = False
    massage: bool = False
    massage_page_light: bool = False
    wake_massage: bool = False

    @property
    def extra_controls(self) -> tuple[tuple[str, str, int, int], ...]:
        return tuple((group.removesuffix("_single"), *_GROUPS[group]) for group in self.groups)

    @property
    def wake_actions(self) -> tuple[str, ...]:
        return (
            *(("zero_g",) if self.zero_g else ()),
            *(("tv",) if self.tv else ()),
            *(("anti_snore",) if self.quiet_sleep else ()),
            "memory_1",
            *(("memory_2",) if self.memory_slots != 1 else ()),
            "none",
        )

    @property
    def direct_presets(self) -> tuple[str, ...]:
        return tuple(
            key
            for key, enabled in (
                ("flat", self.flat),
                ("zero_g", self.zero_g),
                ("tv", self.tv),
                ("qs", self.quiet_sleep or self.tv),
                ("tilt", self.tilt),
                ("memory_1", self.memory_slots >= 1),
                ("memory_2", self.memory_slots == 2),
            )
            if enabled
        )


# Keep the System, Favorites, Massage and Wake-up editor gates independent.
# fmt: off
REMOTES: Final = (
    Remote(("89746", "90882", "91334")),
    Remote(("92063", "91751"), memory_slots=0, light=False),
    Remote(("89925", "90568"), ("extra",)),
    Remote(("90566", "89927", "92169"), tv=True, massage=True, massage_page_light=True, wake_massage=True),
    Remote(("90188", "92177"), ("lumbar",), memory_slots=1, quiet_sleep=True, massage=True, massage_page_light=True, wake_massage=True),
    Remote(("90192",), ("extra",), memory_slots=1, quiet_sleep=True, massage=True, massage_page_light=True, wake_massage=True),
    Remote(("91869", "91871", "92379"), ("extra",), memory_slots=1, tilt=True, massage=True, massage_page_light=True, wake_massage=True),
    Remote(("93567",), ("head_foot",), tv=True),
    Remote(("93372",), ("head_foot",), tv=True, massage=True, massage_page_light=True, wake_massage=True),
    Remote(("93375",), ("midbody",), tv=True, massage=True, wake_massage=True),
    Remote(("93379",), ("extra", "tflat"), tv=True, massage=True, massage_page_light=True, wake_massage=True),
    Remote(("PMT-5019",), ("midbody",), flat=False, zero_g=False),
    Remote(("PMT-5020",), ("head_tilt",), flat=False, zero_g=False, wake_massage=True),
    Remote(("95563",), ("midbody_single", "tflat"), tv=True, massage=True, massage_page_light=True, wake_massage=True),
    Remote(("PMT-5024",), ("midbody_single", "head_tilt_single"), tv=True, massage=True, massage_page_light=True, wake_massage=True),
)
# fmt: on
CODE_INDEX: Final = {code: index for index, remote in enumerate(REMOTES) for code in remote.codes}


def _profile(index: int, remote: Remote) -> OkinNFrameProfile:
    keys = {"head_up": 1, "head_down": 2, "feet_up": 4, "feet_down": 8}
    for key, _, up, down in remote.extra_controls:
        keys |= {f"{key}_up": up, f"{key}_down": down}
    keys.update((key, _PRESETS[key]) for key in remote.direct_presets)
    if remote.memory_slots:
        keys["memory_store"] = 0x10000
    if remote.light:
        keys["light"] = 0x20000
    if remote.massage:
        keys.update(MASSAGE_KEYS)
    return OkinNFrameProfile(
        key=f"ormatek_{index}",
        name=f"OrmatekSmartBed remote {index + 1}",
        bed_types=(BED_TYPE_ORMATEK_SMARTBED,),
        write="response",
        envelope="plain",
        keys=MappingProxyType(keys),
        axes=("head", "feet"),
        execution=STREAM_HOLD,
        hold=Hold(repeat_ms=REFRESH_MS, releases=2, release_after_ms=200, release_ms=100),
        recall=Tap(repeats=1, releases=2),
        memory_slots=remote.memory_slots,
    )


PROFILES: Final = {
    f"ormatek_{index}": _profile(index, remote) for index, remote in enumerate(REMOTES)
}
CHOICES: Final = {
    key: f"Remote {index + 1} · {', '.join(remote.codes)}"
    for index, (key, remote) in enumerate(zip(PROFILES, REMOTES, strict=True))
}
CHOICES_WITH_CODE: Final = {**CHOICES, CODE_ENTRY: "Enter the remote code"}


def resolve(variant: str | None, code: str = "") -> int:
    if variant == CODE_ENTRY and isinstance(code, str) and code in CODE_INDEX:
        return CODE_INDEX[code]
    if variant in PROFILES:
        return int(variant.removeprefix("ormatek_"))
    if variant in (None, "auto"):
        return 0  # Capability preview before setup's required choice.
    raise ValueError("Unknown OrmatekSmartBed remote")
