"""Air-Pedic 1.2.238 receiver choices and base layouts, and what 1.6.219 adds.

Instant Comfort and Personal Comfort 1.6.219 are earlier builds of the same app.
"""

from dataclasses import dataclass, replace
from typing import Final

from ..codec import air_pedic as air
from ..codec import personal_comfort as pc
from ..codec import reverie
from ..codec.myisense import PUMP_SERVICE
from ..execution import NO_EXECUTION_CAPABILITIES, ExecutionCapabilities

PREFIXES: Final = {
    "anm": "anm",
    "ras": "ras",
    "reverie": "reverie",
    "rplc": "reverie",
    "rev": "rev",
}
ROUTES: Final = {
    "anm": "ANM mattress (automatic port detection)",
    "ras": "RAS mattress",
    "reverie": "Reverie or RPLC base",
    "rev": "Other REV base, or a Personal Comfort 1.6 base",
    "rev_lumbar": "Other REV base, or a Personal Comfort 1.6 base, with lumbar controls",
    "comfort_anm": "ANM air unit used with Instant Comfort 1.6 or Personal Comfort 1.6",
    "comfort_ras": "RAS air unit used with Instant Comfort 1.6 or Personal Comfort 1.6",
    "instant_base": "Instant Comfort 1.6 base",
    "instant_base_pillow": "Instant Comfort 1.6 base with adjustable pillow",
}
BASES: Final = frozenset({"reverie", "rev", "rev_lumbar", "instant_base", "instant_base_pillow"})
_THIRD_AXIS: Final = {"rev_lumbar": "lumbar", "instant_base_pillow": "pillow"}


def route(name: str) -> str | None:
    return next((key for prefix, key in PREFIXES.items() if name.lower().startswith(prefix)), None)


@dataclass(frozen=True, slots=True)
class Profile:
    key: str
    service: str
    write: str
    notifications: tuple[tuple[str, str], ...]
    execution: ExecutionCapabilities = NO_EXECUTION_CAPABILITIES

    @property
    def axes(self) -> tuple[str, ...]:
        third = _THIRD_AXIS.get(self.key)
        return ("head", "feet", third) if third else ("head", "feet")

    def accepts(self, name: str) -> bool:
        """The 1.6 apps use the REV service for every base name, so the raw choices do too."""
        found = route(name)
        if self.service == _V2:
            return found in (None, "reverie", "rev")
        return found in (None, self.key.removeprefix("comfort_"))

    @property
    def shared_stop(self) -> bool:
        """Whether one release frame stops every motor."""
        return self.key == "reverie"

    def frame(self, action: str, level: int = 0) -> tuple[str, bytes]:
        return base_frame(self, action, level)


_V2 = pc.reverie_uuid("db801000")
_HOLD = ExecutionCapabilities(hold="latched")
PROFILES: Final = {
    "anm": Profile(
        "anm",
        pc.bluetooth_uuid("ffe5"),
        air.ANM_WRITE,
        ((pc.bluetooth_uuid("ffe0"), air.ANM_NOTIFY), (pc.bluetooth_uuid("ffe5"), air.ANM_WRITE)),
    ),
    "ras": Profile(
        "ras",
        PUMP_SERVICE,
        air.ras_stop()[0],
        tuple((PUMP_SERVICE, air.ras_read(side)) for side in ("left", "right", None)),
    ),
    "reverie": Profile(
        "reverie", pc.V1_SERVICE, pc.V1_WRITE, ((pc.V1_SERVICE, pc.V1_WRITE),), _HOLD
    ),
    **{
        key: Profile(
            key,
            _V2,
            pc.reverie_uuid("db8010d0"),
            tuple(
                (_V2, pc.reverie_uuid("db8010" + suffix))
                for suffix in ("40", "41", "42", "43", "e0")
            ),
            _HOLD,
        )
        for key in ("rev", "rev_lumbar", "instant_base", "instant_base_pillow")
    },
}
PROFILES.update(
    {f"comfort_{pump}": replace(PROFILES[pump], key=f"comfort_{pump}") for pump in ("anm", "ras")}
)

# The two layouts use different command numbers and select different release scopes.
XOR: Final = {
    "head_up": 1,
    "head_down": 3,
    "head_stop": 255,
    "feet_up": 2,
    "feet_down": 4,
    "feet_stop": 255,
    "zero_g": 0x15,
    "anti_snore": 0x16,
    "flat": 5,
    "massage_head": 0x53,
    "massage_foot": 0x54,
    "massage_off": 0x35,
    "light_toggle": 0x5B,
    "resume_1": 0x72,
    "resume_2": 0x71,
    **{f"memory_{i}": 0x10 + i for i in range(1, 5)},
    **{f"save_{i}": 0x20 + i for i in range(1, 5)},
    **{f"full_{i}": 0x40 + i for i in range(1, 5)},
}
OCTETS: Final = {
    **{
        f"{axis}_{direction}": (suffix, value)
        for axis, suffix in (("head", "21"), ("feet", "22"), ("lumbar", "20"))
        for value, direction in enumerate(("stop", "up", "down"))
    },
    "zero_g": ("d0", 1),
    "anti_snore": ("d0", 2),
    "flat": ("d0", 3),
    "massage_head": ("61", 0),
    "massage_foot": ("60", 0),
    "massage_off": ("80", 0),
    "light_on": ("a0", 100),
    "light_off": ("a0", 0),
    **{f"memory_{i}": ("d0", 3 + i) for i in range(1, 5)},
    **{f"save_{i}": ("d0", 0x83 + i) for i in range(1, 5)},
    **{f"full_{i}": ("80", i) for i in range(1, 5)},
}

# Instant Comfort 1.6 moves the pillow with the motor the other apps call lumbar.
PILLOW: Final = {
    f"pillow_{action}": OCTETS[f"lumbar_{action}"] for action in ("stop", "up", "down")
}


def base_frame(profile: Profile, action: str, level: int = 0) -> tuple[str, bytes]:
    if action.startswith("lumbar_") and "lumbar" not in profile.axes:
        raise ValueError("Lumbar is unavailable")
    if action in ("pillow_up", "pillow_down") and "pillow" not in profile.axes:
        raise ValueError("The pillow is unavailable")
    zone = action in ("massage_head", "massage_foot")
    if zone and not 0 <= level <= 10:
        raise ValueError("Invalid massage level")
    if profile.key == "reverie":
        code = XOR[action]
        return pc.V1_WRITE, reverie.frame((code, level) if zone else (code,))
    suffix, value = OCTETS.get(action) or PILLOW[action]
    return pc.base_octet("db8010" + suffix, level * 10 if zone else value)
