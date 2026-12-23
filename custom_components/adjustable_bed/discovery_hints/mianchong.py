"""Mianchong Sleep: the names its app knows without its server.

Its products advertise nothing else that tells them apart. FFF0 is shared by many devices.
"""

from ..const import BED_TYPE_MIANCHONG_SLEEP
from ..profiles.mianchong import BASE_NAMES, SHARED_NAME
from ._hints import names

HINTS = (
    names(*BASE_NAMES, bed_types={BED_TYPE_MIANCHONG_SLEEP}),
    names(SHARED_NAME, bed_types={BED_TYPE_MIANCHONG_SLEEP}, anywhere=True),
)
