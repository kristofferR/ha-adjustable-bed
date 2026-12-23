"""KINGKOIL King Care 1.1.25 (1025), S5 and S7 air-cell mattresses."""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from typing import Final

SIDES: Final = {"L": "left", "R": "right", "C": "combined"}
ZONES: Final = {"S": "shoulder", "W": "waist", "H": "hip", "C": "leg"}
PARTS: Final = ("head", "back", "legs")
RELIEF: Final = ("off", "once", "automatic")
RELAX_MINUTES: Final = ("5", "10", "15")
CARE_ROUNDS: Final = ("3", "4", "5")
ALARM_SLOTS: Final = 5
ALARM_MINUTE_STEP: Final = 10

CONNECT_TIMEOUT: Final = 10.0
START_DELAY: Final = 1.0
# Spacing between two writes, and between a command and the state query after it.
WRITE_GAP: Final = 0.2
POLL_SECONDS: Final = 5.0
CLOCK_DELAY: Final = 0.5
# Safety limits of this integration. The app resends or gives up on its own terms.
WRITE_TIMEOUT: Final = 3.0
REPLY_SECONDS: Final = 1.0
REPLY_ATTEMPTS: Final = 3
LIST_SECONDS: Final = 5.0
# The app asks a moving part for its state every 200 ms. One query a second is enough.
FOLLOW_SECONDS: Final = 1.0
FOLLOW_STEP: Final = 0.25
HISTORY_SECONDS: Final = 30.0


@dataclass(frozen=True, slots=True)
class Transport:
    """Where one receiver takes and sends the text, and whether it is wrapped."""

    write: str
    notify: str
    wrapped: bool = False


PLAIN: Final = Transport(
    "fec26ec4-6d71-4442-9f81-55bc21d658d6", "fec26ec4-6d71-4442-9f81-55bc21d658d6"
)
WRAPPED: Final = Transport(
    "00000002-0000-1000-8000-00805f9b34fb", "00000001-0000-1000-8000-00805f9b34fb", wrapped=True
)


@dataclass(frozen=True, slots=True)
class Model:
    label: str
    single: bool
    posture: bool
    names: tuple[str, ...] = ()
    materials: tuple[int, ...] = ()
    # Zones, relax, pressure relief, alarms, body pressure and history.
    comfort: bool = True

    @property
    def sides(self) -> str:
        return "L" if self.single else "LRC"

    @property
    def sleepers(self) -> str:
        """The physical sides, which care, posture and flat address."""
        return "L" if self.single else "LR"

    @property
    def zones(self) -> tuple[str, ...]:
        """Zone letters, after the empty one for the whole side."""
        return ("", *ZONES) if self.comfort else ("",)


# In the app's own order: the first matching name wins.
MODELS: Final[Mapping[str, Model]] = {
    "s5_single": Model(
        "S5, one sleeper", True, False, ("COWAY-BS", "King-IS", "COWAY-IS"), (4100552, 4100742)
    ),
    "s5_double": Model(
        "S5, two sleepers",
        False,
        False,
        ("COWAY-BK", "King-IK", "COWAY-IK"),
        (4100550, 4100551, 4100740, 4100741),
    ),
    "s7_single": Model(
        "S7, one sleeper", True, True, ("COWAY-DS", "King-WS", "COWAY-WS"), (4100641, 4100739)
    ),
    "s7_double": Model(
        "S7, two sleepers",
        False,
        True,
        ("COWAY-DK", "King-WK", "COWAY-WK"),
        (4100639, 4100640, 4100737, 4100738),
    ),
}
NAMES: Final = tuple(name for model in MODELS.values() for name in model.names)
COMPANY: Final = 0xFFFF


def material(payload: bytes | None) -> int | None:
    """The product code after two unread bytes: "@" and five base-36 digits."""
    if payload is None or len(payload) < 8 or payload[2:3] != b"@":
        return None
    try:
        text = payload[3:8].decode("ascii")
        return int(text, 36) if text.isalnum() else None
    except ValueError:
        return None


def identify(name: str | None, manufacturer_data: Mapping[int, bytes] | None) -> str | None:
    """Return the advertised model. The name decides before the product code."""
    folded = (name or "").lower()
    for key, model in MODELS.items():
        if folded.startswith(tuple(prefix.lower() for prefix in model.names)):
            return key
    code = material((manufacturer_data or {}).get(COMPANY))
    found = next((key for key, model in MODELS.items() if code in model.materials), None)
    if found is None:
        return None
    # The registration sets the size, and its letters repeat in the name's last seven.
    size = name[-6] if name and len(name) >= 7 else ""
    if size.isalnum():
        return f"{found.partition('_')[0]}_{'single' if size == 'S' else 'double'}"
    return found


def transport(name: str | None, characteristics: Collection[str]) -> Transport | None:
    """Pick the route the name's model letter selects.

    Letters I and W are the S5 and S7 names the app sends plain text to. A
    receiver that has only the other route's characteristics gets that route.
    """
    letter = name[-7].upper() if name and len(name) >= 7 else ""
    order = (PLAIN, WRAPPED) if letter in ("", "I", "W") else (WRAPPED, PLAIN)
    return next((t for t in order if {t.write, t.notify}.issubset(characteristics)), None)
