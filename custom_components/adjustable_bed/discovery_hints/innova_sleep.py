"""INNOVA Sleep System and M-Motion Bed receivers.

Both apps list every named device and have no rule for their beds. FE60 is the
Lierda module's service, whose matcher comes from the Jiecang beds that share
it, so this hint only adds the apps to the choices for such a receiver.
"""

from ..codec.innova_sleep import SERVICE
from ..const import BED_TYPE_INNOVA_SLEEP, BED_TYPE_M_MOTION
from ._hints import services

HINTS = (*services(SERVICE, bed_types={BED_TYPE_INNOVA_SLEEP, BED_TYPE_M_MOTION}),)
