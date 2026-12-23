"""LACLOUD Pharaoh's name rule. Many OKIN beds share it, so it only offers the app."""

from ..const import BED_TYPE_LACLOUD_PHARAOH
from ..profiles.lacloud_pharaoh import NAME_TOKEN
from ._hints import names

HINTS = (names(NAME_TOKEN, bed_types={BED_TYPE_LACLOUD_PHARAOH}, anywhere=True),)
