"""Massage Mattress needs a named peripheral and a name in the packet."""

from ..const import BED_TYPE_MASSAGE_MATTRESS
from ..profiles.massage_mattress import NAME
from ._hints import Advertisement, NameHint


class _MattressName(NameHint):
    def matches(self, advertisement: Advertisement) -> bool:
        return bool(advertisement.device_name) and super().matches(advertisement)


HINTS = (
    _MattressName(
        patterns=(NAME,),
        bed_types=frozenset({BED_TYPE_MASSAGE_MATTRESS}),
        anywhere=True,
        packet_name_only=True,
    ),
)
