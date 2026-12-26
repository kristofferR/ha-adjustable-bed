"""AI MATTRESS 3.6.4 (380). Scan admission and screen selection use different names."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final

from . import sensai
from .sensai import SIDES, ZONES, Profile

SCAN_PREFIXES: Final = (
    "H12",
    "M6",
    "Z12",
    "D",
    "L22",
    "T2",
    "MM_IB",
    "MM_IC",
    "sofa",
    "KUKA S8",
    "NEX",
)
_SCAN = re.compile("(?:" + "|".join(SCAN_PREFIXES) + ").*", re.IGNORECASE)
# c single, d air, e motion, f heat, g rates, h M6 grouping, i D2, j D3.
MODELS: Final = {
    "D21": "ci",
    "D22": "cei",
    "D23": "cfi",
    "D24": "cefi",
    "D25": "i",
    "D26": "ei",
    "D27": "fi",
    "D28": "efi",
    "D31": "cj",
    "D32": "cej",
    "D33": "cfj",
    "D34": "cefj",
    "D35": "j",
    "D36": "ej",
    "D37": "fj",
    "D38": "efj",
    "H121": "d",
    "H121B": "d",
    "H122": "d",
    "H122B": "d",
    "H123": "de",
    "H123B": "de",
    "H124": "df",
    "H124B": "df",
    "H125": "def",
    "H125B": "def",
    "H126": "defg",
    "H126B": "defg",
    "H127": "deg",
    "H128": "d",
    "M31S": "cd",
    "M32S": "cd",
    "M33S": "cde",
    "M34S": "cdf",
    "M35S": "cdef",
    "M36S": "cdefg",
    "M37S": "cdeg",
    "M38S": "cdg",
    "M39S": "cdfg",
    "M61": "dh",
    "M61S": "cdh",
    "M62": "dh",
    "M62BS": "cdh",
    "M62S": "cdh",
    "M63": "deh",
    "M63S": "cdeh",
    "M64": "deh",
    "M64S": "cdfh",
    "M65": "dfh",
    "M65BS": "cdefh",
    "M65S": "cdefh",
    "M66": "defh",
    "M66S": "cdefgh",
    "M67": "degh",
    "M67S": "cdegh",
    "M68": "dgh",
    "M68S": "cdgh",
    "M69S": "cdfgh",
    "S8": "def",
    "T21": "f",
    "Z121": "d",
    "Z122": "d",
    "Z123": "de",
    "Z124": "d",
    "Z125": "def",
    "Z126": "defg",
    "Z127": "deg",
    "Z128": "d",
}
PAD_FANS: Final = ("normal", "quiet", "fast")
SOFA_MODES: Final = (
    {"off": 0, "massage": 4, "relax": 2, "gaming": 3},
    {"off": 0, "leisure": 2, "noon_nap": 3, "lift": 6, "movie": 7, "zero_gravity": 4},
)
TILES: Final = {"left_1": 16, "left_2": 32, "right_1": 1, "right_2": 2}
REFRESH_DELAY: Final = 2
CURVE_DELAY: Final = 0.2
TEST_DELAY: Final = 8
PLAN_PENDING: Final = 5
TIMER_GUARD: Final = 4.5


@dataclass(frozen=True, slots=True, kw_only=True)
class MattressProfile(Profile):
    settings: bool
    forced_single: bool
    belt: bool
    factory_reset: bool

    @property
    def alarms(self) -> bool:
        return self.model != "L22" and not (self.pad or self.knead)


def admits(local_name: str | None) -> bool:
    return isinstance(local_name, str) and _SCAN.fullmatch(local_name) is not None


def identify(name: object, manufacturer: dict[int, bytes] | None = None) -> MattressProfile | None:
    if not isinstance(name, str) or not name:
        return None
    token = name.partition("-")[0]
    prefix = name.partition("_")[0]
    second = name.split(" ")[1] if " " in name else ""
    if prefix == "sofa":
        model = "sofa"
    elif prefix == "MM" or name[:3].upper() == "NEX":
        model = "MM" if prefix == "MM" else "NEX"
    elif token == "L22":
        model = "L22"
    else:
        model = token if token in MODELS else second
        if model not in MODELS:
            return None
    flags = MODELS.get(token, "") if model in MODELS else ""
    pages = (
        flags + "".join(f for f in MODELS.get(second, "") if f in "def") if model in MODELS else ""
    )
    if model in MODELS and not set(pages).intersection("defij"):
        return None
    single = "c" in flags
    zones = ZONES if single == ("h" in flags) else ("shoulder", "waist", "hip")
    pad = model in ("MM", "NEX")
    data = next(iter((manufacturer or {}).values()), b"")
    identity = data[:6].hex().upper() if len(data) >= 6 else name
    compact = identity.replace(" ", "")
    return MattressProfile(
        model=model,
        sides=SIDES[:1] if single else SIDES,
        zones=zones if "d" in pages else (),
        motors="e" in pages,
        heat="f" in pages,
        rates="g" in flags,
        knead="i" in flags or "j" in flags,
        vibration="i" in flags,
        pad=pad,
        settings=not (name.startswith("MM") or identity.startswith("AA01")),
        forced_single=pad and ("_S" in name.upper() or "-S" in name.upper()),
        belt=identity.rpartition("_")[2].startswith("1")
        if "_" in identity
        else compact[6:7] in ("1", "9"),
        factory_reset=name.startswith("MM"),
    )


def has_motors(bed_type: str | None, name: object) -> bool:
    """Whether the model in a saved Bluetooth name moves, for AI MATTRESS or SensAI."""
    profile = sensai.identify(name) if bed_type == "sensai" else identify(name)
    return profile is not None and profile.motors
