"""Air-Pedic Adjustable Air Bed 1.2.238 receiver choices and base layouts."""

from dataclasses import dataclass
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
    "rev": "Other REV base",
    "rev_lumbar": "Other REV base with lumbar controls",
}
BASES: Final = frozenset({"reverie", "rev", "rev_lumbar"})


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
        return ("head", "feet", "lumbar") if self.key == "rev_lumbar" else ("head", "feet")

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
        for key in ("rev", "rev_lumbar")
    },
}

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


def base_frame(profile: Profile, action: str, level: int = 0) -> tuple[str, bytes]:
    if action.startswith("lumbar_") and "lumbar" not in profile.axes:
        raise ValueError("Lumbar is unavailable")
    zone = action in ("massage_head", "massage_foot")
    if zone and not 0 <= level <= 10:
        raise ValueError("Invalid massage level")
    if profile.key == "reverie":
        code = XOR[action]
        return pc.V1_WRITE, reverie.frame((code, level) if zone else (code,))
    suffix, value = OCTETS[action]
    return pc.base_octet("db8010" + suffix, level * 10 if zone else value)
