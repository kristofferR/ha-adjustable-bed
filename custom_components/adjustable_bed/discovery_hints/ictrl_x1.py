"""The iCtrl apps use case-sensitive substrings of the Bluetooth device name."""

from ..profiles.ictrl_x1 import B1, K1, X1
from ._hints import names

HINTS = (
    names(
        X1.name_fragment, bed_types={X1.bed_type, K1.bed_type}, anywhere=True,
        device_name_only=True, connectable=True,
    ),
    names(
        B1.name_fragment, bed_types={B1.bed_type}, anywhere=True,
        device_name_only=True, connectable=True,
    ),
)
