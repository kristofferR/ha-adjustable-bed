"""The five local SmartOffice Add Device names."""

from ..const import BED_TYPE_SMARTOFFICE
from ..profiles.smartoffice import OFFICE_MODELS
from ._hints import Case, NameHint

OFFICE = NameHint(
    patterns=tuple(model.prefix for model in OFFICE_MODELS.values()),
    bed_types=frozenset({BED_TYPE_SMARTOFFICE}),
    case=Case.IGNORE_CASE,
)
HINTS = (OFFICE,)
