"""BedFlex lists every device that advertises WiLinke W1, whatever its name.

Many other apps do too, so detection never picks it. The hint only offers it in Reconfigure.
"""

from ..const import BED_TYPE_BEDFLEX
from ..profiles.bedflex import SERVICE_UUID
from ._hints import services

HINTS = services(SERVICE_UUID, bed_types={BED_TYPE_BEDFLEX})
