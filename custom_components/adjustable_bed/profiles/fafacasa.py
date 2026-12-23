"""花花卡莎 1.0 (Fafacasa, com.richmat.fafacasa): one numbered layout per bed.

Its layouts are MLILY Supreme's, down to the names of UZRM's keys. ``ADDED`` and
``REMOVED`` hold the few that differ and ``LACKS`` the ones it does not have.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

APP: Final = "fafacasa"
# The app whose layout table it shares.
TABLE: Final = "mlily_supreme"

HOLD_REFRESH_MS: Final = 120
# The app sends its end code as the finger leaves the button, for a hold and a tap alike.
HOLD_RELEASE_S: Final = 0.0
TAP_RELEASE_S: Final = 0.1
QUERY_INTERVAL_S: Final = 0.3

LACKS: Final = frozenset((
    "3i", "4i", "4it", "5i", "6hrm", "6i", "7i", "awrm", "axrm", "bqrm", "cerm", "cfrm", "cwrm",
    "cxrm", "dfrm", "dgrm", "dnrm", "dzrm", "e1rm", "e6rm", "earm", "ebrm", "eerm", "efrm", "ehrm",
    "elrm", "f0rm", "firm", "fjrm", "frrm", "garm", "qrrm", "xcrm", "xfrm", "xgrm", "xlrm", "zqrm",
))
ADDED: Final[Mapping[str, tuple[int, ...]]] = {
    # A motor page always has both arrows.
    **dict.fromkeys(
        ("6crm", "6drm", "b0rm", "bkrm", "d7rm", "m6rm", "m7rm", "u8rm", "v5rm", "v6rm", "varm"),
        (0x2A,),
    ),
    "uzrm": (0x4C, 0x4E),
    "wyrm": (0x40,),
    "y2rm": (0x23,),
}
REMOVED: Final[Mapping[str, tuple[int, ...]]] = {
    **dict.fromkeys(("bgrm", "bhrm", "birm", "blrm", "bnrm"), (0xA4, 0xA5)),
    "owrm": (0x3E,),
    "r2rm": (0xAF,),
    "ufrm": (0x5E,),
    "uzrm": (0x34, 0x35),
    "y2rm": (0x6F,),
}
# Repeated while held like the motor arrows, where the shared table has a single press.
HELD: Final = frozenset((0x5B, 0x5C))
# These two start and stop the massage: the app labels both On / Off.
LABELS: Final[Mapping[int, str]] = {0x47: "Massage on/off", 0x5E: "Massage on/off"}
UZRM_LABELS: Final[Mapping[int, str]] = {**LABELS, 0x2F: "Nursing", 0x2C: "Nursing"}

# The layout of the app's product dialog, which it opens for a QRRM receiver.
AIR_MATTRESS: Final = "uzrm"
COLOUR_LIGHT: Final = "virm"
AROMA: Final = ("uyrm", "vyrm")
# UZRM's alarm page lists its keys by the names they show.
UZRM_ALARM: Final = (0x58, 0x45, 0x59, 0x2E, 0x2F, 0x30, 0x4C, 0x4E)
UZRM_ALARM_NAMES: Final[Mapping[int, str]] = {0x58: "reading", 0x59: "yoga"}
