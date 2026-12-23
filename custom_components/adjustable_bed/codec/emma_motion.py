"""Emma Motion mattress writes and reports: raw bytes with no framing or checksum."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Literal

type Zone = Literal["shoulder", "hip"]
ZONES: Final[tuple[Zone, Zone]] = ("shoulder", "hip")


def _uuid(short: str) -> str:
    return f"0000{short}-5571-cc8e-f24f-eb3c1a014cfa"


SERVICE: Final = _uuid("2000")
STATE: Final = _uuid("2001")
ERROR: Final = _uuid("2100")
# Indications and requests. It also carries the second hardware's commands.
SETUP: Final = _uuid("2010")
LEVEL: Final = _uuid("2006")
# Characteristics only the first hardware has.
SMART_MODE_V1: Final = _uuid("2005")
RESET_V1: Final = _uuid("2003")
REMOVE_DEVICES_V1: Final = _uuid("2007")
# Says who is in bed and how they lie, so captures and logs hide it.
PRIVATE: Final = frozenset({STATE})

INVENTORY_REQUEST: Final = b"\x08"
_INVENTORY: Final = 0x25
_SUCCEEDED: Final = 0x00
_REFUSED: Final = 0x01

POSTURES: Final = ("empty", "back", "side")
LEVELS: Final = range(6)
ERRORS: Final = (
    "none",
    "initialization_failed",
    "insufficient_shoulder_delta",
    "insufficient_hip_delta",
    "shoulder_leak",
    "hip_leak",
    "pressure_mat_inoperable",
    "both_deltas_insufficient",
    "pump_defective",
    "implausible_shoulder_distance",
    "implausible_hip_distance",
)


@dataclass(frozen=True, slots=True)
class State:
    smart_mode: bool
    posture: str
    current: dict[Zone, int]
    target: dict[Zone, int]
    calibrating: bool


def level_step(zone: Zone, *, firmer: bool) -> bytes:
    """One step softer or firmer. The mattress has no absolute level command."""
    return bytes((ZONES.index(zone), firmer))


def state(data: bytes) -> State | None:
    """A report the app would reject, by length or range, says nothing."""
    if len(data) < 7 or data[1] >= len(POSTURES) or any(v not in LEVELS for v in data[2:6]):
        return None
    return State(
        smart_mode=data[0] == 1,
        posture=POSTURES[data[1]],
        current={"shoulder": data[2], "hip": data[4]},
        target={"shoulder": data[3], "hip": data[5]},
        calibrating=data[6] == 1,
    )


def error(data: bytes) -> str | None:
    return ERRORS[data[0]] if data and data[0] < len(ERRORS) else None


def inventory(data: bytes) -> tuple[str, str] | None:
    """The device type and software version, each behind its length."""
    if len(data) < 2 or data[0] != _INVENTORY:
        return None
    split = 2 + data[1]
    if len(data) <= split or len(data) < (end := split + 1 + data[split]):
        return None
    return (
        data[2:split].decode("utf-8", "replace"),
        data[split + 1 : end].decode("utf-8", "replace"),
    )


def result(data: bytes) -> tuple[int, bool] | None:
    """The request a result answers, and whether it succeeded."""
    if len(data) < 2 or data[0] not in (_SUCCEEDED, _REFUSED):
        return None
    return data[1], data[0] == _SUCCEEDED
