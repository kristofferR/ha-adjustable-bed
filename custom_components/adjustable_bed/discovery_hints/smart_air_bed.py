"""Smart Air Bed uses the trimmed, case-sensitive platform name."""

from ..const import BED_TYPE_SMART_AIR_BED
from ..profiles.smart_air_bed import MODELS, model
from ._hints import Advertisement, NameHint


class _PumpName(NameHint):
    def matches(self, advertisement: Advertisement) -> bool:
        return model(advertisement.device_name) is not None


HINTS = (
    _PumpName(
        device_name_only=True, patterns=tuple(MODELS), bed_types=frozenset({BED_TYPE_SMART_AIR_BED})
    ),
)
