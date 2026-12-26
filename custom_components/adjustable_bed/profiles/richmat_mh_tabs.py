"""Remotes of the Richmat MH apps whose Pillow and Lumbar keys are the other way round.

Most remotes have the pillow on 3F/40 and the lumbar on 41/42. On these the motor page
gives the tab named Pillow the keys 41/42 and the tab named Lumbar 3F/40
(``MotorFrag.setTabData``). Richmat's own app, which names its motors by picture, agrees
on every one it knows, and so do the pages for newer boxes. Left out are GARM, GGRM, LFRM,
LGRM, JPRM, JWRM and BHRN, where the two apps contradict each other, and 7I in MLILY
Supreme, whose own two pages do.
"""

from __future__ import annotations

from typing import Final

PILLOW: Final = (0x41, 0x42)
LUMBAR: Final = (0x3F, 0x40)

# With one motor of the two, these have the pillow. The others have the lumbar.
PILLOW_ONLY: Final = frozenset({"a2rn", "airn", "c5rn", "cwrn", "dzrn", "n4rm"})
# Two lumbar motors and no pillow: 41/42 moves the first and 3F/40 the second.
TWO_LUMBARS: Final = {
    app: frozenset({"cern"}) for app in ("thomas", "americanstar", "wsilver2", "bedtech_classic")
}
_NEWEST: Final = frozenset({
    "7i", "a2rn", "a5rn", "a6rn", "a8rn", "adrn", "aern", "afrn", "airn", "amrn", "anrn",
    "bdrn", "bfrn", "birn", "bkrn", "born", "c4rn", "c5rn", "c6rn", "c7rn", "cgrn", "cjrn",
    "crrn", "csrn", "curn", "cwrn", "cyrn", "czrn", "d1rn", "d2rn", "dbrn", "ddrn", "djrn",
    "dkrn", "dqrn", "dtrn", "dzrn", "eerm", "fgrm", "hlrm", "hrrm", "hwrm", "jtrm", "k5rm",
    "kdrm", "kgrm", "krrm", "ldrm", "lerm", "lhrm", "m2rm", "mqrm", "myrm", "n4rm", "n5rm",
})
EXCHANGED: Final = {
    "thomas": _NEWEST,
    "americanstar": _NEWEST - {"dzrn"},
    "tx": _NEWEST - {
        "cgrn", "cjrn", "crrn", "csrn", "curn", "cwrn", "cyrn", "czrn", "d1rn", "d2rn",
        "dbrn", "ddrn", "djrn", "dkrn", "dqrn", "dtrn", "dzrn",
    },
    "wsilver2": _NEWEST - {"7i", "dbrn", "ddrn", "djrn", "dkrn", "dqrn", "dtrn", "dzrn"},
    "bedtech_classic": _NEWEST - {"czrn", "dbrn", "ddrn", "djrn", "dkrn", "dqrn", "dtrn", "dzrn"},
    "best_mattress": frozenset({"eerm", "hlrm"}),
    "blvd_home": frozenset({"7i", "eerm", "hwrm", "jtrm", "krrm", "lerm"}),
    "harmony": frozenset({"eerm", "hlrm", "hrrm", "hwrm", "jtrm", "kdrm", "kgrm"}),
    "idealbed": frozenset({"7i", "eerm"}),
    "nisco": frozenset({"eerm"}),
    "mlily_supreme": frozenset({"eerm"}),
}
