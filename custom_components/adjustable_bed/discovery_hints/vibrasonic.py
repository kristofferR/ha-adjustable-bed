"""vibrasonic filters on the advertised service before inspecting the name."""

from ..codec.vibra_sonic import SERVICE
from ..const import BED_TYPE_VIBRASONIC
from ._hints import Hint, services

HINTS: tuple[Hint, ...] = services(SERVICE, bed_types={BED_TYPE_VIBRASONIC})
