"""The company ID only gates parsing. A pending bed must also match the product."""

from ..codec.homelink import COMPANY
from ..const import BED_TYPE_HOMELINK
from ._hints import Hint, ManufacturerHint

HINTS: tuple[Hint, ...] = (
    ManufacturerHint(company_id=COMPANY, bed_types=frozenset({BED_TYPE_HOMELINK})),
)
