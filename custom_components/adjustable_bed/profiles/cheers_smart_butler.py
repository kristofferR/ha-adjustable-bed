"""Receiver selection and controls from CHEERS Smart Butler 2.0.3."""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from typing import Final, Literal

from ..beds.relax_motion.catalog import CHEERS, Model
from ..bluetooth_freshness import raw_advertises_128bit_service
from ..codec.relax_motion import SERVICE as MOTOR_SERVICE
from ..execution import LATCHED_HOLD_CEILING_MS, STREAM_HOLD, ExecutionCapabilities
from .cheers_receivers import MATTRESS_EXACT_NAME, MATTRESS_NAME_PREFIXES
from .relax_motion import advertisement, axes

MOTOR_WRITE: Final = "6e403588-b5a3-f393-e0a9-e50e24dcca9e"
MOTOR_NOTIFY: Final = "6e403589-b5a3-f393-e0a9-e50e24dcca9e"
MATTRESS_SERVICE: Final = "0000fff0-0000-1000-8000-00805f9b34fb"
MATTRESS_WRITE: Final = "0000fff3-0000-1000-8000-00805f9b34fb"
MATTRESS_NOTIFY: Final = "0000fff1-0000-1000-8000-00805f9b34fb"
CCCD: Final = "00002902-0000-1000-8000-00805f9b34fb"

MATTRESS: Final = "mattress"
MATTRESS_NAME_PATTERNS: Final = (*MATTRESS_NAME_PREFIXES, "MANWAH")
_SOFA_NAME = re.compile(r"MANWAH(?:_PMD.*|_(?:B|A[123])(?:_[0-9A-F]{4})?)")
_MANAGED_NAME = re.compile(r"MANWAH_(?:[A-Z0-9]+|[^_]+_[0-9A-F]{4})")
_ADDRESS = re.compile(r"(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}")

# All 55 published model rows match the branded CHEERS table byte for byte in
# their control gates. Route, scheduling and command tables are specific here.
MODELS: Final = {str(number): model for number, model in CHEERS.items()}
DEFAULT_LOW: Final = "default_low"
DEFAULT_HIGH: Final = "default_high"
_LOW_MODEL_MAX: Final = 450
# The app supplies the same controls for uncatalogued IDs on either route.
_DEFAULT_MODEL: Final = Model(
    number=0,
    label="Unlisted model (450 or lower)",
    layout="two_back_foot",
    presets=False,
    head_massage=False,
    foot_massage=False,
    light=False,
    initial_memory=2,
    separate_massage_stop=False,
    base=True,
    cosy=False,
    rhythm=False,
)
_DEFAULT_MODELS: Final = {
    DEFAULT_LOW: _DEFAULT_MODEL,
    DEFAULT_HIGH: replace(
        _DEFAULT_MODEL, number=_LOW_MODEL_MAX + 1, label="Unlisted model (above 450)"
    ),
}
PRODUCTS: Final = {
    MATTRESS: "Adjustable mattress",
    **{
        key: f"{model.label} ({key})" if model.label != key else key
        for key, model in MODELS.items()
    },
    **{key: model.label for key, model in _DEFAULT_MODELS.items()},
}
P1_MOVES: Final = {
    "back": (0x101, 0x102),
    "legs": (0x105, 0x106),
    "lumbar": (0x109, 0x10A),
    "all_motors": (0x110, 0x111),
}
P2_MOVES: Final = {"back": (1, 2), "legs": (4, 8), "lumbar": (16, 32)}
P1_STOP: Final = 0x0001
P2_STOP: Final = 0
P1_PRESETS: Final = {
    "flat": 0x111,
    "zero_g": 0x303,
    "anti_snore": 0x301,
    "tv": 0x302,
    "cozy_sleep": 0x601,
}
P2_PRESETS: Final = {"flat": 0x08000000, "zero_g": 0x1000, "anti_snore": 0x8000}
P1_RECALL: Final = (0x311, 0x313, 0x315, 0x317, 0x319)
P1_SAVE: Final = (0x310, 0x312, 0x314, 0x316, 0x318)
P2_RECALL: Final = (0x10000, 0x40000)
# The app sends its save numbers as keys, and there 06 is back down with legs up. Relax
# Motion saves on the same boxes with this command and a tag per memory. The app's
# memories 3 to 5 use the low models' numbers, which only press motor keys here.
P2_SAVE_COMMAND: Final = 0x06
P2_SAVE_TAGS: Final = (0x050000, 0x060000)
MASSAGE: Final = {"head": (0x201, 0x202, 0x203), "foot": (0x204, 0x205, 0x206)}
MASSAGE_ALL_OFF: Final = 0x200
MASSAGE_STOP: Final = {"head": 0x123, "foot": 0x124}
RHYTHM: Final = (0x230, 0x231, 0x000)
QUERY: Final = 0x1201
LIGHT_ON: Final = 0x501
LIGHT_OFF: Final = 0x500
LIGHT_TIMEOUT: Final = 0x1101

DISPATCH_S: Final = 1.0
REFRESH_S: Final = 0.2
TAP_MS: Final = 200
INIT_DELAY_S: Final = 1.0
LATCHED: Final = ExecutionCapabilities(hold="latched", max_hold_ms=LATCHED_HOLD_CEILING_MS)


@dataclass(frozen=True, slots=True)
class Profile:
    route: Literal["p1", "p2", "mattress"]
    service: str
    writer: str
    notifier: str
    motors: tuple[str, ...]
    execution: ExecutionCapabilities
    model: Model | None = None


def profile(product: object) -> Profile | None:
    if product == MATTRESS:
        return Profile(
            MATTRESS, MATTRESS_SERVICE, MATTRESS_WRITE, MATTRESS_NOTIFY, ("all_motors",), LATCHED
        )
    if not isinstance(product, str):
        return None
    model = MODELS.get(product) or _DEFAULT_MODELS.get(product)
    if model is None:
        return None
    high = model.number > _LOW_MODEL_MAX
    return Profile(
        "p2" if high else "p1",
        MOTOR_SERVICE,
        MOTOR_WRITE,
        MOTOR_NOTIFY,
        axes(model),
        STREAM_HOLD if high else LATCHED,
        model,
    )


def _raw_manufacturer_groups(raw: bytes) -> dict[int, bytes] | None:
    """Collect each company's payloads in the order of their Android scan fields."""
    groups: dict[int, bytes] = {}
    offset = 0
    while offset < len(raw):
        length = raw[offset]
        if length == 0:
            break
        end = offset + length + 1
        if end > len(raw):
            return None
        if raw[offset + 1] == 0xFF:
            if length < 3:
                return None
            company = int.from_bytes(raw[offset + 2 : offset + 4], "little")
            groups[company] = groups.get(company, b"") + raw[offset + 4 : end]
        offset = end
    return groups


def advertised_motor_model(manufacturer_data: dict[int, bytes], raw: bytes | None) -> int | None:
    """Recover the app's model number where the scanner preserved the needed bytes."""
    if raw:
        groups = _raw_manufacturer_groups(raw)
        if groups is None:
            return None
        if groups:
            return advertisement(groups)
        if not manufacturer_data and raw_advertises_128bit_service(raw, MOTOR_SERVICE):
            return 0
    if not manufacturer_data:
        return None
    low_byte = min(manufacturer_data) & 0xFF
    # A structured map can collapse repeated fields and change the extended sum.
    return low_byte if low_byte != 0x59 else None


def product_for_motor_model(number: int) -> str:
    key = str(number)
    if key in MODELS:
        return key
    return DEFAULT_HIGH if number > _LOW_MODEL_MAX else DEFAULT_LOW


def address_matches(address: object, confirmed: object) -> bool:
    return (
        isinstance(address, str)
        and isinstance(confirmed, str)
        and _ADDRESS.fullmatch(address) is not None
        and address.casefold() == confirmed.strip().casefold()
    )


def sofa_name(name: object) -> bool:
    return isinstance(name, str) and _SOFA_NAME.fullmatch(name.strip().upper()) is not None


def mattress_name(name: object) -> bool:
    if not isinstance(name, str):
        return False
    name = name.strip().upper()
    return (
        not sofa_name(name)
        and _MANAGED_NAME.fullmatch(name) is None
        and (name == MATTRESS_EXACT_NAME or name.startswith(MATTRESS_NAME_PATTERNS))
    )
