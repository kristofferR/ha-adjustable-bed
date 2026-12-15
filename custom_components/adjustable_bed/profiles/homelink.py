"""LinkJapan HomeLink 22.8, the electric bed only."""

from dataclasses import dataclass, field
from typing import Final

from ..codec.homelink import Pending, Receiver
from ..execution import LATCHED_HOLD_CEILING_MS, ExecutionCapabilities

MODEL: Final = 44984
MAX_ANGLES: Final = {"back": 60.0, "legs": 40.0}
EXECUTION: Final = ExecutionCapabilities(hold="latched", max_hold_ms=LATCHED_HOLD_CEILING_MS)
DIRECTIONS: Final = {
    "back_up": bytes.fromhex("010100"),
    "back_down": bytes.fromhex("010101"),
    "legs_up": bytes.fromhex("020100"),
    "legs_down": bytes.fromhex("020101"),
    "both_up": bytes.fromhex("010100020100"),
    "both_down": bytes.fromhex("010101020101"),
}
STOP: Final = bytes.fromhex("030100")
PRESETS: Final = {"flat": (0, 0), "reading": (60, 10)}
RELEASE_S: Final = 0.2
POLL_S: Final = 5
QUERY_FLUSH_S: Final = 0.05
QUERY_WINDOW_S: Final = 0.3
CONTROL_WINDOW_S: Final = 3
DISCOVERY_WINDOW_S: Final = 30
DISCOVERY_INTERVAL_S: Final = 0.5
REGISTER_INTERVAL_S: Final = 1
REGISTER_ATTEMPTS: Final = 46
SETUP_INTERVAL_S: Final = 1
POLL_INTERVAL_S: Final = 1.5
KEY: Final = "homelink_key"
SOURCE: Final = "homelink_source"
ADDRESS: Final = "homelink_address"
DID: Final = "homelink_did"
SCENES: Final = "homelink_scenes"


@dataclass(frozen=True, slots=True)
class Target:
    mac: str
    source: str
    address: int
    key: bytes = field(repr=False)


def pending_bed(value: bytes, name: str | None) -> bool:
    if (name or "").upper().startswith("XL08"):
        return False
    result = Receiver().parse(value)
    return isinstance(result, Pending) and result.model == MODEL
