"""ZLEEP AI, SLEEPONE AI and SE SLEEP scan for FEC5 service data, whose number names the product."""

from ..codec.zleep import ADVERTISEMENT
from ..const import ZLEEP_BED_TYPES
from ._hints import Hint, ServiceDataHint

HINTS: tuple[Hint, ...] = (
    ServiceDataHint(uuid=ADVERTISEMENT, bed_types=frozenset(ZLEEP_BED_TYPES)),
)
