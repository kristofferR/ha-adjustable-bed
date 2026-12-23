"""Fangchuibo mattresses by the app's case-sensitive name prefixes.

The app also lists ``HLK-BLE``, a common Bluetooth module's default name. It is
no hint: ``detection.suggested_app()`` only suggests the app for a picked device.
"""

from ..const import BED_TYPE_FANGCHUIBO
from ..profiles.fangchuibo import NAMES
from ._hints import names

HINTS = (names(*NAMES, bed_types={BED_TYPE_FANGCHUIBO}),)
