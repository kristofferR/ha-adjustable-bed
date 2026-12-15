"""iCtrl X1 uses the case-sensitive Bluetooth device name, even mid-name."""

from ..const import BED_TYPE_ICTRL_X1
from ..profiles.ictrl_x1 import X1
from ._hints import names

HINTS = (
    names(
        X1.name_fragment, bed_types={BED_TYPE_ICTRL_X1}, anywhere=True,
        device_name_only=True, connectable=True,
    ),
)
