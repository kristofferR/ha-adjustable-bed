"""KomfyD seating receiver records, seat choices and ordinary controls."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import ClassVar, Final

from homeassistant.const import CONF_ADDRESS

from ..beds.kaidi.protocol import (
    normalize_kaidi_manufacturer_payload,
    parse_kaidi_manufacturer_payload,
)
from ..codec.kaidi import node_address
from ..const import (
    BED_TYPE_KOMFYD_SEATING,
    CONF_KAIDI_ROOM_ID,
    CONF_KAIDI_SOFA_ACU_NO,
    CONF_KOMFYD_SEATING_CONFIGURED,
    CONF_KOMFYD_SEATING_RECEIVER,
    CONF_PRODUCT_TYPE,
)
from .comfy import KOMFYD_COMMANDS, ComfyProfile, signed32

SEAT_BUTTONS: Final[dict[int, tuple[int, ...]]] = {
    1: (),
    2: (1, 3),
    3: (3,),
    4: (1,),
    5: (1, 2, 3),
    6: (1, 2),
    7: (2, 3),
    8: (1, 3),
    9: (1,),
    10: (2,),
    11: (3,),
    12: (1, 2, 3),
    13: (1, 2, 3),
    14: (1, 2, 3),
    15: (1, 2, 3),
}
# The bed app shares the motion rows but keeps memory on its first bank.
_SHARED_ACTIONS: Final = (
    "head_up",
    "head_down",
    "head_stop",
    "legs_up",
    "legs_down",
    "legs_stop",
    "lumbar_up",
    "lumbar_down",
    "lumbar_stop",
    "preset_stop",
    "lock",
    "unlock",
    "query",
)
SEATING_COMMANDS: Final[Mapping[str, tuple[int, int, int]]] = {
    **{action: KOMFYD_COMMANDS[action] for action in _SHARED_ACTIONS},
    "upright": (0x1F, 0x20, 0x21),
    "reclined": (0x22, 0x23, 0x24),
    **{f"save_{slot}": (0x24 + slot, 0x2C + slot, 0x34 + slot) for slot in range(1, 5)},
    **{f"memory_{slot}": (0x28 + slot, 0x30 + slot, 0x38 + slot) for slot in range(1, 5)},
}


def valid_actuators(acu: int) -> bool:
    """Check the three descriptor fields checked by the seating app."""
    return 0 <= acu <= 0xFFFF and (acu >> 8 & 7) <= 5 and (acu >> 4 & 15) <= 5 and (acu & 15) <= 5


@dataclass(frozen=True)
class KomfyDSeatingProfile(ComfyProfile):
    """One matching seating receiver with a fresh, single-page seat selector."""

    key: ClassVar[str] = BED_TYPE_KOMFYD_SEATING
    commands: ClassVar[Mapping[str, tuple[int, int, int]]] = SEATING_COMMANDS
    lock_query_timeout_s: ClassVar[float] = 3

    @staticmethod
    def product_for_type(raw: int) -> int:
        return 100 if raw == 1 else 101 if raw <= 4 else 102

    @property
    def seat_buttons(self) -> tuple[int, ...]:
        return SEAT_BUTTONS[self.raw_type]

    @property
    def banks(self) -> tuple[int, ...]:
        # The page opens on seat 1 even if its button is disabled.
        return (1, *(bank for bank in self.seat_buttons if bank != 1))

    def seat_layout(self, bank: int) -> int:
        shift = 4 if bank == 2 or bank == 3 and self.raw_type < 5 else 4 * (bank - 1)
        return self.actuators >> shift & 15

    def motors(self, bank: int) -> tuple[str, ...]:
        match self.seat_layout(bank):
            case 1:
                return ()
            case 2:
                return ("headrest", "recline")
            case _:
                return ("headrest", "footrest", "lumbar")

    @property
    def axes(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(motor for bank in self.banks for motor in self.motors(bank)))

    def opcode(self, action: str, bank: int) -> int:
        group = (
            2
            if bank == 3 and self.raw_type in (2, 3) and action.startswith(("head_", "legs_"))
            else bank
        )
        return self.commands[action][group - 1]


def seating_record(address: str, manufacturer_data: Mapping[int, bytes]) -> dict[str, object]:
    """Read the local record from this receiver's configured advertisement."""
    raw_payload = manufacturer_data.get(0xFFFF, b"")
    normalized = normalize_kaidi_manufacturer_payload(raw_payload)
    ad = parse_kaidi_manufacturer_payload(raw_payload)
    if (
        normalized is None
        or ad is None
        or ad.adv_type not in (1, 2)
        or ad.sofa_type not in SEAT_BUTTONS
        or ad.room_id is None
        or ad.sofa_acu_no is None
        or not valid_actuators(ad.sofa_acu_no)
        or ad.adv_type == 2
        and node_address(normalized[9:15]) != address.upper()
    ):
        return {}
    return {
        CONF_KOMFYD_SEATING_RECEIVER: address.upper(),
        CONF_PRODUCT_TYPE: ad.sofa_type,
        CONF_KAIDI_ROOM_ID: signed32(ad.room_id),
        CONF_KAIDI_SOFA_ACU_NO: ad.sofa_acu_no,
    }


def seating_record_conflicts(
    address: str,
    advertised_address: str,
    manufacturer_data: Mapping[int, bytes],
    profile: KomfyDSeatingProfile,
) -> bool:
    """Whether a Kaidi advertisement contradicts the configured seating receiver."""
    if not manufacturer_data.get(0xFFFF, b"").startswith((b"\xc0\xff", b"\xff\xff\xc0\xff")):
        return False
    record = seating_record(address, manufacturer_data)
    return advertised_address.upper() != address.upper() or (
        record.get(CONF_PRODUCT_TYPE),
        record.get(CONF_KAIDI_ROOM_ID),
        record.get(CONF_KAIDI_SOFA_ACU_NO),
    ) != (profile.raw_type, profile.room, profile.actuators)


def seating_profile(data: Mapping[str, object]) -> KomfyDSeatingProfile:
    address = data.get(CONF_ADDRESS)
    raw = data.get(CONF_PRODUCT_TYPE)
    room = data.get(CONF_KAIDI_ROOM_ID)
    actuators = data.get(CONF_KAIDI_SOFA_ACU_NO)
    if (
        data.get(CONF_KOMFYD_SEATING_CONFIGURED) is not True
        or not isinstance(address, str)
        or not address
        or data.get(CONF_KOMFYD_SEATING_RECEIVER) != address.upper()
        or type(raw) is not int
        or raw not in SEAT_BUTTONS
        or type(room) is not int
        or not -(2**31) <= room < 2**31
        or type(actuators) is not int
        or not valid_actuators(actuators)
    ):
        raise ValueError("A matching configured KomfyD seating receiver is required")
    product = KomfyDSeatingProfile.product_for_type(raw)
    return KomfyDSeatingProfile(product, room, actuators, raw)
