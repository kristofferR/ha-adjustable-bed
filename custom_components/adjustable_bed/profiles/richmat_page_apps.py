"""Richmat's download-page remotes: iLift, 造作新家智能床, 福乐智能, Brentwood Base, Platinum by MLILY,
Dezzen, MIKA and OHKAWA.

They are builds of one app that draws a page of keys per four-letter remote code.
Each newer build has every page of the ones before it, so ``_PAGES`` lists what a
build added. The keys are in the ``innova2`` catalog in ``beds/richmat_classic/data``,
and those of the newest pages in ``milemont``; ``_CHANGES`` holds the few a build draws
differently, and
``richmat_drawn_names.py`` names them. Another build is one more ``APPS`` row.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final, Literal, NamedTuple

from . import richmat_drawn_names

# The catalog that holds these pages, and the one for pages it lacks.
CATALOG: Final = "innova2"
NEWER_CATALOG: Final = "milemont"

type Press = Literal["hold", "tap", "long"]
# Repeated while held.
HOLD: Final = "hold"
# Sent once.
TAP: Final = "tap"
# A tap, and another code after three seconds.
LONG: Final = "long"


class Key(NamedTuple):
    """A key as one build draws it, in place of the catalog's key with this number."""

    node: int
    press: Press
    code: int
    long: int | None = None


class Change(NamedTuple):
    """How some builds draw one remote: their own keys, and the catalog's keys they lack."""

    builds: str
    layout: str
    keys: tuple[Key, ...] = ()
    without: tuple[int, ...] = ()


_FIRST: Final = "ilift zaozuo fule"
_EARLIEST: Final = "ilift zaozuo"
_OLDER: Final = "ilift zaozuo fule brentwood platinum"
_MIDDLE: Final = "zaozuo fule brentwood platinum"
_FULE_ON: Final = "fule brentwood platinum"

# The pages the builds added, from iLift to OHKAWA.
_PAGES: Final = (
    (
        "6BRM 6CRM 6DRM A0RM A1RM A2RM A3RM A6RM A7RM A8RM A9RM AARM B0RM B1RM B2RM B3RM B6RM "
        "B7RM B8RM B8TT B9TT BARM BBRM BCRM BERM BFRM BGRM BHRM BIRM BJRM BKRM BLRM BMRM BNRM "
        "BPRM BZRM D0RM D1RM D2RM D4RM D5RM D6RM D7RM GMRM GVRM I0RM I1RM I2RM I3RM I4RM I5RM "
        "I6RM I7RM I8RM I9RM IARM IBRM ICRM IDRM IERM IFRM IGRM IHRM IIRM IJRM IKRM ILRM IMRM "
        "INRM IORM M3RM M4RM M5RM M6RM M7RM M9RM MARM MLRM MMRM MRRM O0RM O1RM O2RM O3RM O4RM "
        "O5RM O6RM O7RM O8RM OMRM ONRM OORM OPRM OQRM ORRM OSRM OTRM OURM OVRM OWRM OXRM OYRM "
        "OZRM P0RM P1RM P2RM P3RM P4RM P5RM P9RM R2RM R5RM R6RM S9RM SARM T0RM T1RM T2RM T4RM "
        "T5RM T6RM T7RM T8RM T9RM TARM THRM TLRM TWRM TZRM U0RM U1RM U2RM U3RM U4RM U5RM U7RM "
        "U8RM U9RM UARM UBRM UCRM UERM UFRM UGRM UHRM UIRM UJRM UKRM ULRM UMRM UNRM UORM UPRM "
        "UQRM URRM UTRM UVRM UWRM UXRM UYRM UZRM V0RM V1RM V2RM V3RM V4RM V5RM V6RM V7RM V8RM "
        "V9RM VARM VBRM VCRM VDRM VERM VFRM VGRM VHRM VIRM VJRM VKRM VLRM VMRM VNRM VORM VPRM "
        "VQRM VRRM VSRM VTRM VURM VVRM VWRM VXRM VYRM VZRM W0RM W1RM W2RM W3RM W4RM W5RM W6RM "
        "W7RM W8RM W9RM WARM WBRM WCRM WDRM WERM WGRM WHRM WIRM WJRM WKRM WLRM WMRM WNRM WORM "
        "WPRM WQRM WRRM WSRM WTRM WURM WVRM WWRM WXRM WYRM WZRM X0RM X1RM X2RM Y1RM Y2RM Y3RM "
        "Y4RM Y5RM Y6RM Y7RM Y8RM Y9RM YARM YBRM YCRM YDRM YERM YFRM YGRM YHRM YJRM YKRM ZR00 "
        "ZR01 ZR10 ZR11 ZR12 ZR20 ZR21 ZR30 ZR40 ZR50 ZR51 ZR60 ZR70 ZR80 ZRA0 ZRA1 ZRA2 ZRI0"
    ),
    (
        "6ERM 6FRM ABRM ACRM ADRM AERM AFRM AGRM AHRM AIRM AJRM AKRM ALRM AMRM ANRM B4RM B5RM "
        "B9RM BDRM D3RM D8RM IPRM IQRM IRRM ISRM O9RM OARM P6RM T3RM TBRM TCRM TDRM U6RM UDRM "
        "UURM Y0RM YIRM YMRM YNRM YORM YPRM YQRM YRRM"
    ),
    (
        "D9RM TERM X4RM X5RM X6RM X7RM X8RM X9RM XARM XBRM XCRM XDRM XERM XFRM XGRM XHRM XIRM "
        "XJRM XKRM XLRM XMRM XNRM YSRM YTRM YURM YVRM YWRM YXRM YYRM YZRM"
    ),
    (
        "XORM XPRM XQRM XRRM XSRM XTRM XURM XVRM XWRM"
    ),
    (
        "AORM APRM AQRM ARRM ASRM ATRM AURM AVRM AWRM AXRM AYRM AZRM BORM BQRM BRRM BTRM BURM "
        "BVRM BWRM BXRM BYRM C0RM C1RM C2RM C3RM C4RM C5RM C6RM C7RM C8RM C9RM CARM CBRM CCRM "
        "CDRM CERM CGRM CHRM CIRM CJRM CKRM CLRM CMRM CNRM CORM CPRM CQRM CRRM CSRM CTRM CURM "
        "CVRM CWRM CXRM CYRM CZRM DARM DBRM DCRM DDRM DERM DFRM DGRM DHRM DIRM DJRM DKRM DLRM "
        "DMRM DNRM DPRM DQRM DRRM DSRM DTRM DURM DVRM DWRM DXRM DYRM DZRM E0RM E1RM E3RM E4RM "
        "E5RM E6RM E7RM E8RM E9RM ECRM EDRM EFRM EGRM EIRM XXRM XYRM XZRM Z0RM Z1RM Z2RM Z3RM "
        "Z4RM Z5RM Z6RM Z7RM Z8RM Z9RM ZARM ZBRM ZCRM ZDRM ZERM ZFRM ZGRM ZHRM ZIRM ZJRM ZKRM "
        "ZLRM ZMRM ZNRM ZORM ZPRM ZQRM ZRRM ZSRM ZTRM ZURM ZVRM ZWRM ZXRM ZYRM ZZRM"
    ),
    (
        "EJRM EKRM EMRM ENRM EORM EPRM EQRM ERRM ESRM ETRM EURM EVRM EWRM EXRM EYRM EZRM F0RM "
        "F1RM F2RM F3RM F4RM F5RM F6RM F7RM F8RM F9RM FARM FBRM FCRM FDRM FERM FFRM FGRM FHRM "
        "FIRM FJRM FKRM FLRM FMRM FNRM FPRM FQRM FRRM FSRM FTRM FURM FVRM FXRM FYRM FZRM G2RM "
        "G3RM G4RM G5RM G6RM G7RM G8RM G9RM"
    ),
    (
        "GARM GBRM GCRM GDRM GERM GFRM GGRM GHRM GJRM GKRM GNRM GORM GPRM GRRM GSRM GTRM GURM "
        "GWRM GXRM GYRM GZRM H2RM H3RM H5RM H6RM H7RM H8RM H9RM HARM HBRM HCRM HDRM HERM HKRM "
        "HLRM HMRM HNRM HPRM HQRM HRRM HTRM HURM HVRM HWRM HXRM HYRM HZRM J2RM J3RM J4RM J5RM "
        "J6RM J7RM J9RM JBRM JDRM JERM JFRM JGRM JHRM JJRM JKRM JLRM JMRM JNRM JPRM JQRM JRRM "
        "JSRM JWRM JZRM K2RM K5RM K6RM K7RM K8RM K9RM KARM KBRM KCRM KERM KFRM KGRM KHRM KJRM "
        "KKRM KMRM KNRM KPRM KQRM KVRM KXRM KYRM L3RM L4RM L5RM L8RM L9RM LCRM LFRM LGRM LJRM "
        "LLRM LMRM LNRM LQRM LRRM LSRM"
    ),
)
_CHANGES: Final = (
    Change(_OLDER, "A6RM", (
        Key(1, HOLD, 0x24), Key(2, HOLD, 0x25), Key(3, HOLD, 0x26),
        Key(4, HOLD, 0x27), Key(5, TAP, 0x31), Key(6, LONG, 0x45, 0x66),
    )),
    Change("zaozuo fule brentwood platinum dezzen", "I3RM", (Key(15, TAP, 0x3C),)),
    Change(_OLDER, "IARM", (Key(3, TAP, 0x45, 0x66),)),
    Change(_OLDER, "MLRM", (Key(19, TAP, 0x61),)),
    Change(_OLDER, "P2RM", (Key(14, TAP, 0x46),)),
    Change(_OLDER, "TARM", (Key(2, LONG, 0x46, 0x69),)),
    Change(_FIRST, "A8RM", (), (5,)),
    Change(_FULE_ON, "XARM", (Key(6, LONG, 0x45, 0x66),)),
    Change(_FULE_ON, "XIRM", (), (20,)),
    Change("brentwood platinum", "X9RM", (Key(15, HOLD, 0x29), Key(18, HOLD, 0x2A))),
    Change("brentwood platinum", "XWRM", (Key(2, HOLD, 0x43), Key(5, HOLD, 0x44))),
    Change("ohkawa", "AHRM", (Key(12, TAP, 0x5E),)),
    Change("ilift", "BNRM", (Key(17, TAP, 0x5F),)),
    Change("dezzen", "C6RM", (Key(9, HOLD, 0x31), Key(10, HOLD, 0x6C))),
    Change("dezzen", "C7RM", (Key(5, HOLD, 0x31), Key(6, HOLD, 0x6C))),
    Change("ohkawa", "CPRM", (Key(16, TAP, 0x47),)),
    Change("ohkawa", "DERM", (Key(20, TAP, 0x5F),)),
    Change("ohkawa", "DVRM", (Key(15, TAP, 0x3C),)),
    Change("ohkawa", "E1RM", (Key(19, TAP, 0x5F),)),
    Change("dezzen", "E3RM", (Key(4, LONG, 0x46, 0x69), Key(6, LONG, 0x45, 0x66))),
    Change("ohkawa", "EQRM", (Key(12, TAP, 0xCB),)),
    Change("ohkawa", "G5RM", (Key(12, TAP, 0xF0),)),
    Change("ohkawa", "G6RM", (Key(12, TAP, 0xF0),)),
    Change("ohkawa", "GXRM", (), (2,)),
    Change("fule", "X9RM", (Key(15, HOLD, 0x29), Key(18, HOLD, 0x2A), Key(22, TAP, 0x5E))),
    Change("platinum", "XVRM", (Key(19, TAP, 0x5E),)),
    Change("ilift", "YERM", (Key(20, TAP, 0x5E),)),
    Change("zaozuo", "YMRM", (Key(14, TAP, 0x48),), (18, 19, 20)),
    Change("zaozuo", "YPRM", (Key(15, TAP, 0x48),)),
    Change("zaozuo", "YRRM", (Key(5, LONG, 0x59, 0x65), Key(6, LONG, 0x58, 0x64))),
)
# builds, remote, and the keys it offers as alarms where the catalog has others.
_ALARMS: Final[tuple[tuple[str, str, tuple[int, ...]], ...]] = (
    (_OLDER, "A9RM", (0x58, 0x46, 0x45, 0x4C, 0x2E, 0x4E, 0x5D, 0x2F)),
    (_OLDER, "O8RM", (0x46, 0x2E, 0x45, 0x2F)),
    (_OLDER, "TARM", (0x58, 0x46, 0x45, 0x2E, 0x2F, 0x4C, 0x4E)),
    ("zaozuo fule brentwood platinum dezzen", "VIRM", (0x45, 0x46, 0x2E)),
    (_OLDER, "WVRM", (0x46,)),
    (_OLDER, "YERM", (0x58, 0x59, 0x2E, 0x2F, 0x46, 0x45)),
    (_MIDDLE, "D3RM", ()),
    (_MIDDLE, "T3RM", (0x45,)),
    (_MIDDLE, "UFRM", (0x58, 0x59, 0x45, 0x2E, 0x2F)),
    (_FULE_ON, "X9RM", (0x2E, 0x2F)),
    (_FULE_ON, "XARM", (0x2E, 0x45)),
    (_FULE_ON, "XERM", (0x59,)),
    (_EARLIEST, "I1RM", (0x58, 0x45, 0x2E, 0x2F, 0x4C, 0x4E)),
    (_EARLIEST, "VORM", ()),
    ("brentwood platinum", "XSRM", (0x58, 0x59)),
    ("brentwood platinum", "XURM", (0x58, 0x59, 0x45, 0x46)),
    ("ohkawa", "FARM", (0x46, 0x45, 0x2E, 0x2F, 0x4C, 0x4E)),
    ("ohkawa", "FHRM", (0x58, 0x59, 0x46, 0x45, 0x2E)),
    ("ohkawa", "K6RM", ()),
    ("ohkawa", "LRRM", (0x58, 0x2F, 0x46, 0x59)),
    ("ilift", "O7RM", ()),
    ("ilift", "T5RM", ()),
    ("ilift", "UFRM", ()),
    ("ilift", "VJRM", ()),
    ("ilift", "WNRM", ()),
    ("ilift", "WXRM", ()),
    ("ilift", "WYRM", (0x46,)),
    ("ilift", "YARM", (0x46,)),
)
# builds, key, and the name a build's own picture gives it.
_NAMES: Final[tuple[tuple[str, str, str], ...]] = (
    ("dezzen mika ohkawa", "T3RM.12", "Massage on/off"),
    ("dezzen mika ohkawa", "UZRM.10", "Movie"),
    ("dezzen mika ohkawa", "UZRM.11", "Nursing"),
    ("dezzen mika ohkawa", "UZRM.12", "Anti-snore"),
    ("dezzen mika ohkawa", "UZRM.3", "Sleep"),
    (_FULE_ON, "X6RM.10", "TV"),
    (_FULE_ON, "X9RM.13", "Pillow forward"),
    (_FULE_ON, "X9RM.15", "Head and foot up"),
    (_FULE_ON, "X9RM.16", "Pillow back"),
    (_FULE_ON, "X9RM.17", "Light"),
    (_FULE_ON, "X9RM.18", "Head and foot down"),
    ("brentwood platinum", "XSRM.6", "Legs up"),
    ("ilift", "A9RM.2", "Right head up"),
    ("ilift", "A9RM.3", "Foot up"),
    ("ilift", "A9RM.5", "Right head down"),
    ("ilift", "A9RM.6", "Foot down"),
    ("ohkawa", "AHRM.12", "Massage off"),
    ("ohkawa", "BFRM.6", "Zero gravity"),
    ("ilift", "BNRM.17", "Massage timer 10 minutes"),
    ("ilift", "BNRM.20", "Massage timer or off"),
    ("ohkawa", "DERM.20", "Massage timer 10 minutes"),
    ("ohkawa", "DERM.21", "Massage timer or off"),
    ("ohkawa", "E1RM.19", "Massage timer 10 minutes"),
    ("ohkawa", "E1RM.22", "Massage timer or off"),
    ("ohkawa", "V2RM.5", "Lumbar up"),
    ("ohkawa", "V2RM.8", "Lumbar down"),
    ("ilift", "VDRM.15", "Massage on/off"),
    ("fule", "X9RM.22", "Massage on/off"),
    ("platinum", "XVRM.19", "Massage on/off"),
)


@dataclass(frozen=True, slots=True)
class PageApp:
    """One build: the pages it has, how it reads a Bluetooth name, and its own timing."""

    key: str
    name: str
    package: str
    version: str
    # How many of ``_PAGES`` it has.
    pages: int
    # Names whose keys repeat every 110 ms instead of 150.
    fast_names: tuple[str, ...] = ()
    # Wait before the start-up frame.
    startup_ms: int = 300
    # Newer builds list more receivers.
    numbered_names: bool = True
    cool_touch: bool = False
    # Alarm presets the build cannot combine with a massage.
    single_alarms: frozenset[int] = frozenset()
    # Its alarm page takes a preset or a massage, never both.
    one_alarm_action: bool = False
    # Alarm keys its pages mark but its alarm page passes over.
    ignored_alarms: frozenset[int] = frozenset()
    # Its menu can put receivers in a group.
    groups: bool = True
    # The speech commands work on ``VOICE_LAYOUTS``.
    voice: bool = True
    # The light timer counts whole minutes, up to 15, with a code of its own for "stays on".
    lamp_minutes: bool = False

    @property
    def layouts(self) -> tuple[str, ...]:
        return tuple(sorted(" ".join(_PAGES[: self.pages]).split()))

    @property
    def aliases(self) -> dict[str, str]:
        """Bluetooth name prefixes and typed codes that open another page."""
        return {
            "B6RU": "B6RM",
            "ZR90": "S9RM",
            "200IV2": "A8RM",
            "FC200": "A8RM",
            "400I": "A0RM",
            "800I": "A1RM",
            "MPE_HJ001": "ZRA2",
            "MPE_HJ002": "TWRM",
            "MPE_HJ003": "WPRM",
            "MPE_HJ005": "WPRM",
            "MPE_HJ006": "BNRM",
            "MPE_HJ008": "BLRM",
            "MPE_HJ010": "ZRA2",
            **({"200I": "A8RM"} if self.numbered_names else {}),
            **(
                {
                    "208A14": "A8RM",
                    "200U&I": "A0RM",
                    "MPE_HJ011": "ZRA2",
                    "MPE_HJ012": "ZRA2",
                }
                if self.cool_touch
                else {}
            ),
        }

    def layout_for_name(self, name: str, *, russian: bool = False) -> str | None:
        """The page the app opens for a receiver, or None when it asks for the code."""
        upper = name.strip().upper()
        code = next(
            (self.aliases[upper[:n]] for n in range(9, 3, -1) if upper[:n] in self.aliases),
            upper[:4],
        )
        if russian and code == "OTRM":
            code = "O0RM"
        return code if code in self.layouts else None

    def scan_matches(self, name: str | None) -> bool:
        """Whether the app lists a receiver with this Bluetooth name."""
        upper = (name or "").strip().upper()
        if len(upper) < 4:
            return False
        asks = ("QRRM", *(("COOL TOUCH", "209A05") if self.cool_touch else ()))
        # The two typed codes are not receiver names.
        return upper.startswith(asks) or (
            upper[:4] not in ("B6RU", "ZR90") and self.layout_for_name(upper) is not None
        )

    def keys(self, layout: str) -> tuple[tuple[Key, ...], tuple[int, ...]]:
        """This build's own keys on a page, and the catalog's keys it lacks."""
        return next(
            (
                (change.keys, change.without)
                for change in _CHANGES
                if change.layout == layout and self.key in change.builds.split()
            ),
            ((), ()),
        )

    def alarms(self, layout: str) -> tuple[int, ...] | None:
        """The keys a page offers as alarms, or None for the catalog's own."""
        return next(
            (
                codes
                for builds, page, codes in _ALARMS
                if page == layout and self.key in builds.split()
            ),
            None,
        )

    def key_name(self, layout: str, node: int, code: int | None) -> str | None:
        """What a key of this build shows."""
        own = next(
            (
                name
                for builds, key, name in _NAMES
                if key == f"{layout}.{node}" and self.key in builds.split()
            ),
            None,
        )
        return own or richmat_drawn_names.drawn_name(layout, node, code)


APPS: Final[Mapping[str, PageApp]] = {
    app.key: app
    for app in (
        PageApp(
            "ilift", "iLift Bed Control", "com.richmat.ilift", "1.0.0", 1,
            startup_ms=0,
            numbered_names=False,
            single_alarms=frozenset({0x30, 0x59}),
        ),
        PageApp(
            "zaozuo", "造作新家智能床 (ZaoZuo)", "com.richmat.zaozuo", "1.0.0", 2,
            numbered_names=False,
        ),
        PageApp(
            "fule", "福乐智能 (Fule)", "com.richmat.fule", "1.0.0", 3, fast_names=("TWRM",)
        ),
        PageApp(
            "brentwood", "Brentwood Base", "com.richmat.brentwood", "1.0", 4,
            fast_names=("TWRM",),
        ),
        PageApp(
            "platinum", "Platinum by MLILY", "com.richmat.platinum", "1.0.1", 4,
            fast_names=("TWRM",),
        ),
        PageApp(
            "dezzen", "Dezzen", "com.richmat.dezzen", "1.0", 5,
            fast_names=("TWRM", "MLRM"),
            cool_touch=True,
            groups=False,
            voice=False,
        ),
        PageApp(
            "mika", "MIKA control", "com.richmat.mika", "1.0.1", 6,
            ignored_alarms=frozenset({0x6B}),
            fast_names=("TWRM", "MLRM"),
            cool_touch=True,
            groups=False,
            voice=False,
        ),
        PageApp(
            "ohkawa", "OHKAWA", "com.richmat.ohkawa", "1.0.0", 7,
            fast_names=("TWRM", "MLRM"),
            cool_touch=True,
            groups=False,
            voice=False,
            lamp_minutes=True,
            one_alarm_action=True,
        ),
    )
}

# The remotes with a voice button, and what its phrases send: code and whether it is held.
VOICE_LAYOUTS: Final = frozenset({"OSRM", "W0RM", "W3RM", "W9RM", "WARM", "YJRM"})
VOICE_KEYS: Final[Mapping[int, bool]] = {
    0x24: True, 0x25: True, 0x26: True, 0x27: True,
    0x58: False, 0x59: False, 0x45: False, 0x46: False,
    0x2E: False, 0x2F: False, 0x30: False, 0x31: False, 0x47: False,
}
# "Stop" ends the movement a phrase started, and the massage.
VOICE_STOP: Final = 0x47
# Its light key sends the code of its Head and foot up key on a one-byte connection.
NO_ONE_BYTE_LIGHT: Final = frozenset({"MMRM"})
# Tabs that send the bed's side instead of a numbered mode.
SIDE_LAYOUTS: Final = frozenset({
    "DHRM", "DIRM", "DQRM", "DWRM", "ECRM", "EPRM", "F5RM", "FNRM", "G4RM", "GHRM", "GSRM",
    "HKRM", "J7RM", "JMRM", "JQRM", "KARM",
})
# A slider with 0, 2, 3 and 5 hours for the fans these remotes draw.
FAN_TIMER_LAYOUTS: Final = frozenset({"D1RM", "D9RM"})
