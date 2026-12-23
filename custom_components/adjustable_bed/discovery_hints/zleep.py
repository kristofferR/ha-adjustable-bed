"""ZLEEP AI scans for FEC5 service data alone; its program number names the product."""

from ..codec.zleep import ADVERTISEMENT
from ..const import BED_TYPE_ZLEEP
from ._hints import Hint, ServiceDataHint

HINTS: tuple[Hint, ...] = (
    ServiceDataHint(uuid=ADVERTISEMENT, bed_types=frozenset({BED_TYPE_ZLEEP})),
)
