"""INNOVA Sleep System receivers.

The app lists every named device and has no rule for its beds. FE60 is the
Lierda module's service, whose matcher comes from the Jiecang beds that share
it, so this hint only adds the app to the choices for such a receiver.
"""

from ..codec.innova_sleep import SERVICE
from ..const import BED_TYPE_INNOVA_SLEEP
from ._hints import services

HINTS = (*services(SERVICE, bed_types={BED_TYPE_INNOVA_SLEEP}),)
