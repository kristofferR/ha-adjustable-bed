"""One air mattress receiver, selected app and registration-specific controls."""

from dataclasses import dataclass
from typing import Final

from . import berex

SERVICE: Final = "4880c12c-fdcb-4077-8920-a450d7f9b907"
CHANNEL: Final = "fec26ec4-6d71-4442-9f81-55bc21d658d6"
CCCD: Final = "00002902-0000-1000-8000-00805f9b34fb"
IOBED: Final = "iobed"
MOBILE_APPS: Final = {
    "iobed_remote": "iOBED Remote",
    "adaptive_sleep": "Adaptive Sleep",
    "auto_pilot": "Auto Pilot",
    IOBED: "iOBED",
}
APPS: Final = {**MOBILE_APPS, berex.APP: berex.LABEL}
MOBILE_POLL: Final = 5.0
MOBILE_STEP: Final = 1.0
MOBILE_REPLY: Final = 1.0
MOBILE_IO: Final = 3.0
MOBILE_START: Final = 0.2
MOBILE_BATCH: Final = 0.1
MOBILE_PENDING: Final = 2.0
MOBILE_SETTINGS: Final = 5.0
# iOBED names no service. It skips the 16-bit ones below, which Qt can name.
IOBED_SKIPPED: Final = (
    range(0x1000, 0x1003),
    range(0x1101, 0x1109),
    range(0x110A, 0x1110),
    range(0x1112, 0x1113),
    range(0x1115, 0x1128),
    range(0x112D, 0x113C),
    range(0x1200, 0x1205),
    range(0x1303, 0x1306),
    range(0x1400, 0x1403),
    range(0x1800, 0x180B),
    range(0x180D, 0x1815),
    range(0x1816, 0x1817),
    range(0x1818, 0x1820),
)
IOBED_POLL: Final = 0.3
IOBED_STEP: Final = 0.2
IOBED_RELIEF: Final = 0.5
# The app reads today's sleep when its page opens. Home Assistant has no page to open.
IOBED_SLEEP: Final = 3600.0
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
    variant: str = "auto"
    single: bool = False

    @property
    def mobile(self) -> bool:
        return self.variant in MOBILE_APPS

    @property
    def history(self) -> bool:
        """iOBED gets older nights from its web service, never from the mattress."""
        return self.variant != IOBED

    @property
    def sides(self) -> str:
        return "L" if self.single else "LRC" if self.cow else "LR"


STANDARD: Final = Profile("standard", False)
COW: Final = Profile("cow", True)
MOBILE: Final = {
    (variant, single): Profile(
        f"{variant}_{'single' if single else 'dual'}", False, variant, single
    )
    for variant in MOBILE_APPS
    for single in (True, False)
}
BEREX: Final = {
    key: Profile(key, False, berex.APP, model.single) for key, model in berex.MODELS.items()
}
PROFILES: Final = {
    profile.key: profile for profile in (STANDARD, COW, *MOBILE.values(), *BEREX.values())
}


def registration(code: str, name: str | None, variant: str = "auto") -> Profile | None:
    """Use UTF-16 offsets on the original code. Only KingKoil and BEREX trim it."""
    if variant == berex.APP:
        model = berex.identify(code, name)
        return BEREX[model] if model else None
    units = (code.strip() if variant == "auto" else code).encode("utf-16-le", "surrogatepass")
    if len(units) != 36 or not name:
        return None
    if variant in MOBILE_APPS:
        # iOBED also matches the product type, as in "A-12345".
        suffix = units[8:10] + b"-\x00" + units[26:] if variant == IOBED else units[26:]
        tail = name.encode("utf-16-le", "surrogatepass")[-len(suffix) :]
        if (
            tail.decode("utf-16-le", "surrogatepass").casefold()
            != suffix.decode("utf-16-le", "surrogatepass").casefold()
        ):
            return None
        return MOBILE[variant, units[8:10] == b"C\x00"]
    if variant != "auto":
        return None
    prefix = units[:6].decode("utf-16-le", "surrogatepass")
    cow = prefix == COW_PREFIX
    suffix = units[8:10] + (units[10:12] if cow else b"-\x00") + units[26:]
    if name.lower().startswith(prefix.lower()) and name.encode(
        "utf-16-le", "surrogatepass"
    ).endswith(suffix):
        return COW if cow else STANDARD
    return None
