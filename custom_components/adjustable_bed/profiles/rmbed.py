"""RMBed 1.1.5 and RMSmart Bed 1.0.2: two builds of one Richmat app.

Both draw their screens from one table of numbered layouts, which
``beds/richmat_mh/data/rmbed.json.gz`` holds once, with the few rows only one of
them has. The builds differ in how they choose the layout: RMSmart Bed reads it
from the receiver's name, RMBed opens the same one for almost every receiver.
"""

from __future__ import annotations

from typing import Final, Literal

RMBED: Final = "rmbed"
RM_SMART_BED: Final = "rm_smart_bed"
BUILDS: Final = (RMBED, RM_SMART_BED)

HOLD_REFRESH_MS: Final = 80
TAP_RELEASE_S: Final = 0.1
INIT_DELAY_S: Final = 0.1

# RMBed opens these two on its own; its remote number dialog opens any other.
RMBED_DEFAULT: Final = "uzrm"
RMBED_NAMED: Final = "6hrm"
# The one layout with RMBed's air mattress page.
AIR_MATTRESS: Final = "uzrm"

# fmt: off
SURFACES: Final = (
    "2i", "3i", "3i_2", "4i", "4i_2", "4it", "5i", "6brm", "6crm", "6drm", "6erm", "6frm", "6hrm",
    "6i", "7i", "7irm", "a0rm", "a1rm", "a2rm", "a2rn", "a3rm", "a3rn", "a5rn", "a6rm", "a6rn",
    "a7rm", "a7rn", "a8rm", "a8rn", "a9rm", "aarm", "abrm", "acrm", "acrn", "adrm", "adrn",
    "aerm", "aern", "afrm", "afrn", "agrm", "ahrm", "airm", "airn", "ajrm", "akrm", "akrn",
    "alrn", "amrn", "anrn", "arrn", "asrm", "atrn", "aurm", "aurn", "awrm", "awrn", "axrm",
    "azrn", "b0rm", "b1rm", "b1rn", "b2rm", "b3rm", "b3rn", "b4rm", "b4rn", "b5rm", "b5rn",
    "b6rm", "b6ru", "b7rm", "b8rm", "b8tt", "b9rm", "b9rn", "b9tt", "barm", "barn", "bbrm",
    "bcrm", "bcrn", "bdrm", "bdrn", "berm", "bern", "bfrm", "bfrn", "bgrm", "bgrn", "bhrm",
    "bhrn", "birm", "birn", "bjrm", "bkrm", "bkrn", "blrm", "blrn", "bmrm", "bmrn", "bnrm",
    "bnrn", "born", "bprm", "bprn", "bqrm", "brrn", "bsrn", "btrm", "btrn", "burn", "bvrm",
    "bwrm", "bzrm", "bzrn", "c3rn", "c4rn", "c5rn", "c6rn", "c7rn", "c8rn", "cerm", "cern",
    "cfrm", "cgrn", "cirn", "cjrn", "cnrn", "crrn", "csrn", "ctrn", "curn", "cwrm", "cwrn",
    "cxrm", "cxrn", "cyrm", "cyrn", "czrn", "d0rm", "d1rm", "d1rn", "d2rm", "d2rn", "d3rn",
    "d4rm", "d5rm", "d6rm", "d7rm", "d9rn", "darn", "dbrn", "ddrn", "dern", "dfrm", "dgrm",
    "dirm", "dirn", "djrn", "dkrn", "dlrn", "dmrn", "dnrm", "dnrn", "dorn", "dprn", "dqrn",
    "drrn", "dtrm", "dtrn", "durn", "dvrn", "dxrn", "dyrn", "dzrm", "dzrn", "e1rm", "e1rn",
    "e2rn", "e3rn", "e4rn", "e5rm", "e6rm", "earm", "ebrm", "eerm", "efrm", "efrn", "egrn",
    "ehrm", "ehrn", "eirn", "ejrn", "ekrn", "elrm", "elrn", "emrn", "enrn", "eorm", "eprn",
    "esrm", "esrn", "eurn", "evrn", "ewrn", "exrn", "eyrn", "ezrn", "f0rm", "f1rn", "f2rn",
    "f5rn", "f6rn", "f7rn", "f8rn", "f9rn", "farm", "farn", "fbrm", "fbrn", "fcrn", "fgrm",
    "fhrm", "firm", "fjrm", "fmrm", "fnrm", "frrm", "fsrm", "ftrm", "g8rm", "g9rm", "garm",
    "ggrm", "ghrm", "gkrm", "glrm", "gmrm", "gorm", "gqrm", "grrm", "gsrm", "h2rm", "h4rm",
    "h9rm", "harm", "hbrm", "hlrm", "hnrm", "hqrm", "hrrm", "hsrm", "hvrm", "hwrm", "hxrm",
    "hyrm", "i0rm", "i1rm", "i2rm", "i3rm", "i4rm", "i5rm", "i6rm", "i7rm", "i8rm", "i9rm",
    "iarm", "ibrm", "icrm", "idrm", "ierm", "ifrm", "igrm", "ihrm", "iirm", "ijrm", "ikrm",
    "ilrm", "imrm", "inrm", "iorm", "iprm", "iqrm", "irrm", "isrm", "j2rm", "j3rm", "j7rm",
    "j8rm", "jcrm", "jkrm", "jmrm", "jprm", "jtrm", "jurm", "jvrm", "jwrm", "jxrm", "jyrm",
    "k3rm", "k4rm", "k5rm", "k6rm", "karm", "kdrm", "kgrm", "khrm", "kjrm", "klrm", "kprm",
    "krrm", "ksrm", "ktrm", "kurm", "kwrm", "l4rm", "l5rm", "l6rm", "l7rm", "larm", "lbrm",
    "ldrm", "lerm", "lfrm", "lgrm", "lhrm", "lkrm", "llrm", "lprm", "ltrm", "m2rm", "m3rm",
    "m4rm", "m5rm", "m6rm", "m7rm", "m8rm", "m9rm", "marm", "mbrm", "mlrm", "mmrm", "mnrn",
    "mprm", "mprn", "mqrm", "mrrm", "msrm", "mtrm", "murm", "mvrm", "mwrm", "mxrm", "myrm",
    "n2rm", "n3rm", "n4rm", "n5rm", "o0rm", "o1rm", "o2rm", "o3rm", "o4rm", "o5rm", "o6rm",
    "o7rm", "o8rm", "o9rm", "oarm", "omrm", "onrm", "oorm", "oqrm", "orrm", "osrm", "otrm",
    "ourm", "ovrm", "owrm", "oxrm", "oyrm", "ozrm", "p0rm", "p1rm", "p2rm", "p3rm", "p4rm",
    "p5rm", "p6rm", "p9rm", "r2rm", "r5rm", "r6rm", "s9rm", "sarm", "t0rm", "t1rm", "t2rm",
    "t3rm", "t4rm", "t5rm", "t6rm", "t7rm", "t8rm", "t9rm", "tarm", "tbrm", "thrm", "tlrm",
    "twrm", "tzrm", "u0rm", "u1rm", "u2rm", "u3rm", "u4rm", "u5rm", "u6rm", "u7rm", "u8rm",
    "u9rm", "uarm", "ucrm", "udrm", "uerm", "ufrm", "ugrm", "uhrm", "uirm", "ujrm", "ukrm",
    "ulrm", "umrm", "unrm", "uorm", "uprm", "uqrm", "urrm", "utrm", "uurm", "uvrm", "uwrm",
    "uxrm", "uyrm", "uzrm", "v0rm", "v1rm", "v2rm", "v3rm", "v4rm", "v5rm", "v6rm", "v7rm",
    "v8rm", "v9rm", "varm", "vbrm", "vcrm", "vdrm", "verm", "vfrm", "vgrm", "vhrm", "vhrn",
    "virm", "vjrm", "vkrm", "vlrm", "vmrm", "vnrm", "vorm", "vprm", "vqrm", "vrrm", "vsrm",
    "vtrm", "vurm", "vvrm", "vwrm", "vxrm", "vyrm", "vzrm", "w0rm", "w1rm", "w2rm", "w3rm",
    "w4rm", "w5rm", "w6rm", "w7rm", "w8rm", "w9rm", "warm", "wbrm", "wcrm", "wdrm", "werm",
    "wgrm", "whrm", "wirm", "wjrm", "wkrm", "wlrm", "wmrm", "wnrm", "worm", "wprm", "wqrm",
    "wrrm", "wsrm", "wtrm", "wurm", "wvrm", "wwrm", "wxrm", "wyrm", "wzrm", "x1rm", "x2rm",
    "xcrm", "xfrm", "xgrm", "xirm", "xlrm", "xtrm", "xzrm", "y0rm", "y1rm", "y2rm", "y3rm",
    "y4rm", "y5rm", "y6rm", "y7rm", "y8rm", "y9rm", "yarm", "ybrm", "ycrm", "ydrm", "yerm",
    "yfrm", "ygrm", "yhrm", "yirm", "yjrm", "ykrm", "ymrm", "ynrm", "yorm", "yprm", "z8rm",
    "zqrm", "zr00", "zr01", "zr10", "zr11", "zr12", "zr20", "zr21", "zr30", "zr40", "zr50",
    "zr51", "zr60", "zr70", "zr80", "zr90", "zra0", "zra1", "zra2", "zri0",
)
# Without a saved number RMSmart Bed draws these named receivers differently.
UNNUMBERED: Final = (
    "a2rn", "a5rn", "a6rn", "a8rn", "adrn", "aern", "afrn", "airn", "amrn", "anrn", "arrn",
    "b3rn", "b4rn", "barn", "bdrn", "bfrn", "bgrn", "birn", "bkrn", "born", "bprn", "burn",
    "c4rn", "c5rn", "c6rn", "c7rn", "cern", "cfrm", "cgrn", "cjrn", "crrn", "csrn", "curn",
    "cwrn", "cyrn", "czrn", "d1rn", "d2rn", "dbrn", "ddrn", "djrn", "dkrn", "dqrn", "dtrn",
    "durn", "dzrn", "eerm", "efrn", "egrn", "elrn", "enrn", "evrn", "eyrn", "ezrn", "f2rn",
    "farn", "fbrn", "fcrn", "fgrm", "garm", "ggrm", "grrm", "hlrm", "hrrm", "hwrm", "hxrm",
    "hyrm", "jprm", "jtrm", "jvrm", "jwrm", "jxrm", "k5rm", "kdrm", "kgrm", "krrm", "larm",
    "ldrm", "lerm", "lfrm", "lgrm", "lhrm", "m2rm", "mprm", "mqrm", "msrm", "mtrm", "murm",
    "mvrm", "mwrm", "mxrm", "myrm", "n2rm", "n4rm", "n5rm", "vhrn", "yarm",
)
# Layouts whose alarm page keeps a weekly schedule.
WEEKLY: Final = frozenset((
    "amrn", "b1rn", "bzrn", "c3rn", "c4rn", "c6rn", "c7rn", "c8rn", "cern", "cjrn", "cnrn",
    "crrn", "csrn", "curn", "cxrn", "cyrn", "czrn", "d2rn", "dbrn", "ddrn", "dern", "dnrn",
    "dorn", "dqrn", "drrn", "dtrn", "dvrn", "dxrn", "dyrn", "dzrn", "e2rn", "ehrn", "eprn",
    "ezrn", "f2rn", "f5rn", "f6rn", "f7rn", "f8rn", "f9rn", "farn", "fbrn", "kjrm", "n2rm",
    "n3rm", "n4rm", "n5rm",
))
# fmt: on
_ONLY_SMART_BED: Final = frozenset({"vhrn"})


def surfaces(app: str) -> tuple[str, ...]:
    """The numbers this build's remote dialog accepts."""
    if app == RMBED:
        return tuple(key for key in SURFACES if key not in _ONLY_SMART_BED)
    return SURFACES


def models(app: str) -> tuple[str, ...]:
    if app == RMBED:
        return surfaces(app)
    return (*SURFACES, *(f"{key}_plain" for key in UNNUMBERED))


def model_for_name(
    app: str, name: str
) -> tuple[str | None, Literal["choose_model", "unknown_model"] | None]:
    """The layout a build opens for a receiver picked from its scan list."""
    prefix = name[:4].lower()
    unnamed = prefix == "qrrm" or name[:10].lower() == "cool touch"
    if not unnamed and prefix not in surfaces(app):
        return None, "unknown_model"
    if app == RMBED:
        return RMBED_NAMED if prefix == RMBED_NAMED else RMBED_DEFAULT, None
    if unnamed:
        return None, "choose_model"
    return f"{prefix}_plain" if prefix in UNNUMBERED else prefix, None
