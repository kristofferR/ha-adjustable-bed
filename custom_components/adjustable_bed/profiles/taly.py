"""Ordinary Taly profiles from TALY SLEEP 0.2.84 (2084)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final

from ..codec.taly import BROADCAST, Family

CONF_TALY_PIN: Final = "taly_pin"
BEDSTEAD: Final = "bedstead"
SEALY: Final = "sealy-trial"
MONO_V1: Final = "mono-v1"
MONO_V2: Final = "mono-v2"
STEREO: Final = "stereo-v2"
CHUNK_LIMIT: Final = 20
CHUNK_DELAY: Final = 0.05
MOVEMENT_DEADTIME: Final = 0.1
AIRBAG_RELEASE_DELAY: Final = 0.097
AIRBAG_POLL_INTERVAL: Final = 1.011
TEMPERATURE_POLL_INTERVAL: Final = 5.101

_SUFFIX = r"[0-9A-F]{5}"
_NORMALIZE = str.maketrans(":;<=>?", "ABCDEF")
_SCOPE = re.compile(r"-([0-9A-F]{8})$")
TRIMIX = (
    ("3", "3", 3),
    ("3-3", "33", 3),
    ("3-6", "36", 3),
    ("3-9", "39", 3),
    ("3-12", "3C", 3),
    ("6", "6", 6),
    ("6-6", "66", 6),
    ("6-12", "6C", 6),
    ("12", "12", 12),
)
_A3_PROGRAMS = (
    ("Back massage", 0x10),
    ("Yoga", 0x0C),
    ("Hip massage", 0x1D),
    ("Wave massage", 0x12),
    ("Leg massage", 0x15),
)
_A6_PROGRAMS = (
    ("Mixed massage", 3),
    ("Wave massage", 0x12),
    ("Back massage", 5),
    ("Cradle massage", 4),
    ("Yoga", 0x0C),
)


@dataclass(frozen=True, slots=True)
class AirbagProfile:
    chambers: int
    autofit_max: int
    defaults: tuple[int, ...]
    programs: tuple[tuple[str, int], ...] = ()
    pump_counts: tuple[int, ...] = ()
    trial: bool = False

    @property
    def massage_codes(self) -> tuple[int, ...]:
        if self.trial:
            return (3,)
        # The A3 back settings menu uses decimal 10; its shortcut uses hex 10.
        return tuple(10 if opcode == 0x10 else opcode for _, opcode in self.programs)


AIRBAGS: Final = {
    3: AirbagProfile(3, 9, (2, 3, 2), _A3_PROGRAMS, (1, 2)),
    6: AirbagProfile(6, 9, (2, 2, 2, 3, 2, 2), _A6_PROGRAMS, (2, 3, 4)),
    12: AirbagProfile(12, 9, (0, 0, 2, 2, 3, 2, 2, 2, 2, 0, 0, 0), _A6_PROGRAMS, (2, 3, 4)),
}
TRIAL: Final = AirbagProfile(12, 50, AIRBAGS[12].defaults, trial=True)


@dataclass(frozen=True, slots=True)
class Profile:
    key: str
    name: str
    pattern: str
    family: Family
    airbag: AirbagProfile | None = None


PROFILES: Final = {
    profile.key: profile
    for profile in (
        Profile(BEDSTEAD, "Taly bed frame", r"TL-B-.*?[0-9A-F]{8}", Family.BED),
        Profile(SEALY, "Sealy Trial A12", f"TL-A-A01{_SUFFIX}", Family.AIRBAG, TRIAL),
        Profile(MONO_V1, "Taly temperature mono v1", f"TL-W-B01{_SUFFIX}", Family.TEMPERATURE),
        Profile(MONO_V2, "Taly temperature mono v2", f"C1-1-B01{_SUFFIX}", Family.TEMPERATURE),
        Profile(STEREO, "Taly temperature stereo v2", f"C1-2-B02{_SUFFIX}", Family.TEMPERATURE),
        *(
            Profile(
                f"{prefix}{key.lower()}",
                f"{label} A{key}",
                f"{name}-{suffix}-{identifier}{_SUFFIX}",
                kind,
                AIRBAGS[chambers],
            )
            for key, suffix, chambers in TRIMIX
            for prefix, label, name, kind, identifier in (
                (
                    "airbag-a",
                    "Trimix airbag",
                    "TL-A",
                    Family.AIRBAG,
                    f"A{'01' if chambers == 12 else f'1{chambers}'}",
                ),
                (
                    "hub-a",
                    "Trimix hub",
                    "TL-Q",
                    Family.HUB,
                    f"F{'01' if chambers == 12 else f'1{chambers}'}",
                ),
            )
        ),
    )
}


def identify(name: str | None) -> tuple[Profile, bytes] | None:
    """Select an admitted name with a valid, unicast application address."""
    if not name:
        return None
    normalized = name.upper().translate(_NORMALIZE)
    match = _SCOPE.search(normalized)
    if not match:
        return None
    scope = bytes.fromhex(match[1])
    if scope == BROADCAST:
        return None
    for profile in PROFILES.values():
        if re.fullmatch(profile.pattern, normalized):
            return profile, scope
    return None


def valid_pin(pin: object) -> bool:
    return isinstance(pin, str) and re.fullmatch(r"[0-9A-Fa-f]{0,6}", pin) is not None
