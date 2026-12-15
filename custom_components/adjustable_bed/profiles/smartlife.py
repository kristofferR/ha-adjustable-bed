"""KingKoil Smartlife 1.1.1, one receiver with registration-specific features."""

from dataclasses import dataclass
from typing import Final

SERVICE: Final = "4880c12c-fdcb-4077-8920-a450d7f9b907"
CHANNEL: Final = "fec26ec4-6d71-4442-9f81-55bc21d658d6"
COW_PREFIX: Final = "COW"
REPLY_SECONDS: Final = 2.0
HISTORY_DELAY: Final = 2.0
POLL_SECONDS: Final = 2.0
SETTLE_SECONDS: Final = 0.5
REFRESH_DELAY: Final = 5.0
ALARM_DELAY: Final = 1.0
ALARM_TIMEOUT: Final = 5.0
RELAX_DELAY: Final = 10.0
DURATIONS: Final = ("5", "10", "20", "30")
RELIEF: Final = ("off", "once", "automatic")
SIDES: Final = {"L": "left", "R": "right", "C": "combined"}
ZONES: Final = {"S": "shoulder", "W": "waist", "H": "hip", "C": "leg"}


@dataclass(frozen=True, slots=True)
class Profile:
    key: str
    cow: bool

    @property
    def sides(self) -> str:
        return "LRC" if self.cow else "LR"


STANDARD: Final = Profile("standard", False)
COW: Final = Profile("cow", True)
PROFILES: Final = {profile.key: profile for profile in (STANDARD, COW)}


def registration(code: str, name: str | None) -> Profile | None:
    """Match the actual local name using Dart UTF-16 offsets. Retain only the route."""
    units = code.strip().encode("utf-16-le", "surrogatepass")
    if len(units) != 36 or not name:
        return None
    prefix = units[:6].decode("utf-16-le", "surrogatepass")
    cow = prefix == COW_PREFIX
    suffix = units[8:10] + (units[10:12] if cow else b"-\x00") + units[26:]
    if name.lower().startswith(prefix.lower()) and name.encode(
        "utf-16-le", "surrogatepass"
    ).endswith(suffix):
        return COW if cow else STANDARD
    return None
