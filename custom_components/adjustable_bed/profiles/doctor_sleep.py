"""DoctorSleep 1.3.5. Only the single-bed picker and named BLE receivers."""

from typing import Final

APP: Final = "doctor_sleep"
# fmt: off
SURFACES: Final = (
    "3i", "4i", "4it", "5i", "6brm", "6crm", "6drm", "6erm", "6frm", "6hrm", "6i",
    "7i", "7irm", "a0rm", "a1rm", "a2rm", "a2rn", "a3rm", "a3rn", "a5rn", "a6rm", "a6rn",
    "a7rm", "a7rn", "a8rm", "a8rn", "a9rm", "aarm", "abrm", "acrm", "acrn", "adrm", "adrn",
    "aerm", "aern", "afrm", "afrn", "agrm", "ahrm", "airm", "airn", "ajrm", "akrm", "akrn",
    "alrn", "amrn", "anrn", "arrn", "asrm", "atrn", "aurm", "aurn", "awrm", "awrn", "axrm",
    "azrn", "b0rm", "b1rm", "b1rn", "b2rm", "b3rm", "b3rn", "b4rm", "b4rn", "b5rm", "b6rm",
    "b6ru", "b7rm", "b8rm", "b8tt", "b9rm", "b9tt", "barm", "bbrm", "bcrm", "bdrm", "berm",
    "bfrm", "bgrm", "bhrm", "birm", "bjrm", "bkrm", "blrm", "bmrm", "bnrm", "bprm", "bqrm",
    "btrm", "bzrm", "cerm", "cfrm", "cwrm", "cxrm", "cyrm", "d0rm", "d1rm", "d2rm", "d4rm",
    "d5rm", "d6rm", "d7rm", "dfrm", "dgrm", "dirm", "dnrm", "dtrm", "dzrm", "e1rm", "e5rm",
    "e6rm", "earm", "ebrm", "eerm", "efrm", "ehrm", "elrm", "eorm", "esrm", "f0rm", "farm",
    "fbrm", "fgrm", "fhrm", "firm", "fjrm", "fmrm", "fnrm", "frrm", "fsrm", "ftrm", "g8rm",
    "g9rm", "garm", "ggrm", "ghrm", "gkrm", "glrm", "gmrm", "gorm", "gqrm", "grrm", "gsrm",
    "h2rm", "h4rm", "h9rm", "harm", "hbrm", "hlrm", "hnrm", "hqrm", "hrrm", "hsrm", "hvrm",
    "hwrm", "hxrm", "hyrm", "i0rm", "i1rm", "i2rm", "i3rm", "i4rm", "i5rm", "i6rm", "i7rm",
    "i8rm", "i9rm", "iarm", "ibrm", "icrm", "idrm", "ierm", "ifrm", "igrm", "ihrm", "iirm",
    "ijrm", "ikrm", "ilrm", "imrm", "inrm", "iorm", "iprm", "iqrm", "irrm", "isrm", "j2rm",
    "j3rm", "j7rm", "j8rm", "jcrm", "jkrm", "jmrm", "jprm", "jtrm", "jurm", "jxrm", "jyrm",
    "k3rm", "k4rm", "k5rm", "k6rm", "karm", "kdrm", "kgrm", "khrm", "kjrm", "klrm", "kprm",
    "krrm", "ksrm", "ktrm", "kurm", "kwrm", "l4rm", "l5rm", "l6rm", "l7rm", "larm", "lbrm",
    "ldrm", "lerm", "lfrm", "lgrm", "lhrm", "lkrm", "llrm", "lprm", "ltrm", "m2rm", "m3rm",
    "m4rm", "m5rm", "m6rm", "m7rm", "m8rm", "m9rm", "marm", "mbrm", "mlrm", "mmrm", "mprm",
    "mqrm", "mrrm", "msrm", "mtrm", "murm", "mvrm", "mwrm", "mxrm", "myrm", "n2rm", "n3rm",
    "n4rm", "n5rm", "o0rm", "o1rm", "o2rm", "o3rm", "o4rm", "o5rm", "o6rm", "o7rm", "o8rm",
    "o9rm", "oarm", "omrm", "onrm", "oorm", "oqrm", "orrm", "osrm", "otrm", "ourm", "ovrm",
    "owrm", "oxrm", "oyrm", "ozrm", "p0rm", "p1rm", "p2rm", "p3rm", "p4rm", "p5rm", "p6rm",
    "p9rm", "r2rm", "r5rm", "r6rm", "s9rm", "sarm", "t0rm", "t1rm", "t2rm", "t3rm", "t4rm",
    "t5rm", "t6rm", "t7rm", "t8rm", "t9rm", "tarm", "tbrm", "thrm", "tlrm", "twrm", "tzrm",
    "u0rm", "u1rm", "u2rm", "u3rm", "u4rm", "u5rm", "u6rm", "u7rm", "u8rm", "u9rm", "uarm",
    "ucrm", "udrm", "uerm", "ufrm", "ugrm", "uhrm", "uirm", "ujrm", "ukrm", "ulrm", "umrm",
    "unrm", "uorm", "uprm", "uqrm", "urrm", "utrm", "uurm", "uvrm", "uwrm", "uxrm", "uyrm",
    "uzrm", "v0rm", "v1rm", "v2rm", "v3rm", "v4rm", "v5rm", "v6rm", "v7rm", "v8rm", "v9rm",
    "varm", "vbrm", "vcrm", "vdrm", "verm", "vfrm", "vgrm", "vhrm", "virm", "vjrm", "vkrm",
    "vlrm", "vmrm", "vnrm", "vorm", "vprm", "vqrm", "vrrm", "vsrm", "vtrm", "vurm", "vvrm",
    "vwrm", "vxrm", "vyrm", "vzrm", "w0rm", "w1rm", "w2rm", "w3rm", "w4rm", "w5rm", "w6rm",
    "w7rm", "w8rm", "w9rm", "warm", "wbrm", "wcrm", "wdrm", "werm", "wgrm", "whrm", "wirm",
    "wjrm", "wkrm", "wlrm", "wmrm", "wnrm", "worm", "wprm", "wqrm", "wrrm", "wsrm", "wtrm",
    "wurm", "wvrm", "wwrm", "wxrm", "wyrm", "wzrm", "x1rm", "x2rm", "xcrm", "xfrm", "xgrm",
    "xlrm", "xtrm", "xzrm", "y0rm", "y1rm", "y2rm", "y3rm", "y4rm", "y5rm", "y6rm", "y7rm",
    "y8rm", "y9rm", "yarm", "ybrm", "ycrm", "ydrm", "yerm", "yfrm", "ygrm", "yhrm", "yirm",
    "yjrm", "ykrm", "ymrm", "ynrm", "yorm", "yprm", "z8rm", "zqrm", "zr00", "zr01", "zr10",
    "zr11", "zr12", "zr20", "zr21", "zr30", "zr40", "zr50", "zr51", "zr60", "zr70", "zr80",
    "zr90", "zra0", "zra1", "zra2", "zri0",
)
# fmt: on

# With no saved surface number, these names use different motor tabs or button layouts.
# fmt: off
UNNUMBERED: Final = (
    "a2rn", "a5rn", "a6rn", "a8rn", "adrn", "aern", "afrn", "airn", "amrn", "anrn", "b3rn",
    "b4rn", "cfrm", "eerm", "garm", "ggrm", "hlrm", "hrrm", "hwrm", "hxrm", "hyrm", "jprm",
    "jtrm", "jxrm", "k5rm", "kdrm", "kgrm", "krrm", "larm", "ldrm", "lerm", "lfrm", "lgrm",
    "lhrm", "m2rm", "mqrm", "msrm", "mtrm", "murm", "mvrm", "mwrm", "mxrm", "myrm", "n2rm",
    "n4rm", "n5rm", "yarm",
)
# fmt: on

WEEKLY: Final = frozenset(("amrn", "b1rn", "kjrm", "n2rm", "n3rm", "n4rm", "n5rm"))
WAIST_MODES: Final = (
    "off",
    "left_relax",
    "left_wake",
    "right_relax",
    "right_wake",
    "both_decompress",
)
