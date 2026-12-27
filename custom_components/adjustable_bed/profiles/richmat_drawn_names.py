"""What each key of a Richmat remote shows, for the apps that draw their pages from XML.

These apps draw every key as a picture and reuse one code for different things:
``2F`` is Memory 2 on most remotes and a FLAT key on two of them. A key is named
after its picture. ``CODE_NAMES`` is what a code's picture usually shows, and
``DRAWN`` lists the keys that show something else, as ``<remote>.<key>`` with the
key number of the catalog that ``richmat_page_apps.py`` takes the page from.

Read by eye from the pictures of the apps there, which draw the same picture on
the same key except for the names that file lists. Edited by hand.
"""

from __future__ import annotations

from functools import cache
from typing import Final

CODE_NAMES: Final[dict[int, str]] = {
    0x21: "Head up and foot down",
    0x22: "Head down and foot up",
    0x23: "Head and foot up, one touch",
    0x24: "Head up",
    0x25: "Head down",
    0x26: "Foot up",
    0x27: "Foot down",
    0x29: "Head and foot up",
    0x2A: "Head and foot down",
    0x2B: "Save memory 1",
    0x2C: "Save memory 2",
    0x2D: "Save memory 3",
    0x2E: "Memory 1",
    0x2F: "Memory 2",
    0x30: "Memory 3",
    0x31: "Flat",
    0x32: "Head massage on/off",
    0x33: "Foot massage on/off",
    0x34: "Massage intensity up",
    0x35: "Massage intensity down",
    0x36: "Massage speed up",
    0x37: "Massage speed down",
    0x38: "Pulse massage",
    0x39: "Wave massage",
    0x3A: "Constant massage",
    0x3B: "Aroma",
    0x3C: "Light",
    0x3D: "Head up, one touch",
    0x3E: "Foot up, one touch",
    0x3F: "Motor 3 up",
    0x40: "Motor 3 down",
    0x41: "Motor 4 up",
    0x42: "Motor 4 down",
    0x43: "Motor 3+4 up",
    0x44: "Motor 3+4 down",
    0x45: "Zero gravity",
    0x46: "Anti-snore",
    0x47: "Massage off",
    0x48: "Massage mode",
    0x4B: "Massage intensity down",
    0x4C: "Head massage intensity up",
    0x4D: "Head massage intensity down",
    0x4E: "Foot massage intensity up",
    0x4F: "Foot massage intensity down",
    0x58: "TV",
    0x59: "Lounge",
    0x5A: "Massage off",
    0x5B: "Tilt head end up",
    0x5C: "Tilt foot end up",
    0x5D: "Massage on/off",
    0x5E: "Massage off",
    0x5F: "Massage timer 10 minutes",
    0x61: "Massage timer 30 minutes",
    0x62: "Factory reset",
    0x63: "Massage timer 20 minutes",
    0x64: "Save TV",
    0x65: "Save lounge",
    0x66: "Save zero gravity",
    0x67: "Massage intensity 1",
    0x68: "Massage intensity 3",
    0x69: "Save anti-snore",
    0x6B: "Zero gravity 2",
    0x6C: "Flat 2",
    0x6F: "Massage on/off",
    0x70: "Relax",
    0x71: "Motor 5 up",
    0x72: "Motor 5 down",
    0x73: "Motor 6 up",
    0x74: "Motor 6 down",
    0x75: "Light off",
    0x76: "Motion massage 15 minutes",
    0x84: "Lock",
    0x8C: "Unwind",
    0x8E: "Sleep",
    0x90: "Motion massage 30 minutes",
    0x91: "Lumbar memory",
    0x93: "Wake up",
    0x96: "Whole bed up",
    0x97: "Whole bed down",
    0xA1: "Massage timer 10 minutes",
    0xA2: "Massage timer 20 minutes",
    0xA3: "Massage timer 30 minutes",
    0xA4: "Head massage intensity up",
    0xA5: "Foot massage intensity up",
    0xB2: "Memory 4",
    0xB7: "Cycle music volume",
    0xB8: "Cycle music track",
    0xB9: "Music off",
    0xBA: "Side sleep",
    0xBC: "Sync on",
    0xBD: "Sync off",
    0xD0: "Motor 7 up",
    0xD1: "Motor 7 down",
    0xD2: "Previous music track",
    0xD3: "Next music track",
    0xD4: "Music volume up",
    0xD5: "Music volume down",
    0xD6: "Music massage mode",
    0xD7: "Play or pause music",
    0xD8: "Bluetooth music on/off",
    0xF0: "Yoga",
    0xF2: "Reading",
    0xF4: "Memory 5",
    0xF6: "Flat deep sleep",
}

# "Motor 3" and "Motor 4" are keys that show only an arrow. "Program" is the older remotes' SET
# key. "GM1" to "GM6" are printed on the keys. 62 resets the bed on every other remote, so UZRM's
# key says so, although it shows a child lock.
DRAWN: Final[dict[str, str]] = {
    "Anti-snore": "TARM.2 WCRM.2",
    "Anti-snore (memory 3)": "U0RM.12 UZRM.12",
    "Assisted get-up": (
        "DJRM.6 DKRM.6 DLRM.6 EVRM.6 EWRM.6 FDRM.6 FFRM.6 H8RM.10 JSRM.6 L3RM.6 LCRM.6 LQRM.6"
    ),
    "Back down": "BBRM.1 BERM.12 I5RM.15 OVRM.1 T1RM.12 W8RM.2",
    "Back massage intensity up": (
        "AARM.11 DJRM.12 DKRM.12 DLRM.12 ETRM.15 F7RM.15 FRRM.14 G7RM.12 GJRM.12 H8RM.14 HNRM.15 "
        "IHRM.13 KMRM.14 LQRM.17 O3RM.14 O9RM.14 WJRM.15 WKRM.15 X7RM.16 X9RM.19 XHRM.16 XIRM.16 "
        "XKRM.14 XVRM.16 Z2RM.14 Z8RM.14 ZR51.19"
    ),
    "Back sleep": "ADRM.20",
    "Back up": "BBRM.2 BERM.9 I5RM.12 OVRM.2 T1RM.10 W8RM.1",
    "Backrest down and footrest up": "LNRM.4",
    "Backrest up and footrest down": "LNRM.6",
    "Chair position": "CMRM.8 ZVRM.7",
    "Comfort sleep": "HNRM.12",
    "Deep sleep": "BLRM.10 BNRM.10 CERM.15 F8RM.5 JRRM.3 OARM.11 ZDRM.15 ZRA2.9",
    "Entertainment": "OARM.7",
    "Factory reset": "EQRM.12",
    "Fan clockwise": "J2RM.18 J3RM.18 J7RM.21",
    "Fan counterclockwise": "J2RM.20 J3RM.20 J7RM.23",
    "Fan mode": "J2RM.16 J3RM.16 J7RM.19 ZERM.19 ZWRM.13",
    "Fan off": "D1RM.12 D3RM.13 D9RM.12 J2RM.21 J3RM.21 J7RM.24",
    "Fan timer 10 minutes": "ZERM.20",
    "Fan timer 2 hours": "D3RM.16 J2RM.24 J3RM.24 J7RM.27 ZWRM.15",
    "Fan timer 20 minutes": "ZERM.21",
    "Fan timer 3 hours": "D3RM.17 J2RM.25 J3RM.25 J7RM.28 ZWRM.16",
    "Fan timer 30 minutes": "ZERM.22",
    "Fan timer 5 hours": "D3RM.18 J2RM.26 J3RM.26 J7RM.29 ZWRM.17",
    "Fan timer or off": "ZERM.17 ZWRM.19",
    "Favorite": "ABRM.2",
    "Flat": "BLRM.11 BNRM.11 GVRM.10 WPRM.8 WQRM.5 X0RM.12",
    "Flat deep sleep": "DDRM.5 WLRM.5 Y4RM.5",
    "Foot down": "DARM.5 WXRM.5 Z6RM.5 ZRRM.12 ZSRM.5",
    "Foot down, one touch": "OWRM.6",
    "Foot fan": "D1RM.13 D3RM.14 D9RM.13 J2RM.17 J3RM.17 J7RM.20 ZERM.16 ZWRM.14",
    "Foot massage intensity up": "VURM.14 VVRM.11 VWRM.11",
    "Foot up": "DARM.2 WXRM.2 Z6RM.2 ZRRM.11 ZSRM.2",
    "Functional comfort": "AYRM.1",
    "GM1 (head up)": "GMRM.1",
    "GM2 (head down)": "GMRM.2",
    "GM3 (foot up)": "GMRM.3",
    "GM4 (foot down)": "GMRM.4",
    "GM5 (head and foot up)": "GMRM.5",
    "GM6 (head and foot down)": "GMRM.6",
    "Head and foot down": "KHRM.9",
    "Head and foot up": "LMRM.1",
    "Head and lumbar": "U3RM.12",
    "Head comfort": "AYRM.10",
    "Head down": "C6RM.4 C7RM.10 EURM.9 EZRM.4 GVRM.8 ZNRM.10 ZRRM.10",
    "Head down, one touch": "OWRM.3",
    "Head fan": "D1RM.11 D3RM.12 D9RM.11 J2RM.15 J3RM.15 J7RM.18 ZERM.14 ZWRM.12",
    "Head massage intensity down": "GVRM.9",
    "Head massage intensity up": "GVRM.2 VURM.16 VVRM.13 VWRM.13 WDRM.14 WERM.14",
    "Head massage on/off": "B1RM.3 GVRM.5 T3RM.12",
    "Head up": "C6RM.2 C7RM.8 EURM.6 EZRM.2 GVRM.4 ZNRM.8 ZRRM.8",
    "Headrest down": "LNRM.3 M5RM.19",
    "Headrest up": "LNRM.1 M5RM.16 UNRM.5",
    "Hold mode": "APRM.3 AQRM.3 BRRM.3 C2RM.4 C9RM.3 YFRM.3 YGRM.3",
    "Left foot down": "AHRM.14 ZTRM.14",
    "Left foot up": "AHRM.11 ZTRM.11",
    "Left head down": (
        "A9RM.4 AHRM.4 CDRM.7 CGRM.13 DARM.4 JWRM.7 KQRM.7 O7RM.7 UGRM.9 WXRM.4 XYRM.7 Z6RM.4 "
        "ZFRM.7 ZGRM.4 ZSRM.4 ZTRM.4"
    ),
    "Left head up": (
        "A9RM.1 AHRM.1 CDRM.4 CGRM.10 DARM.1 JWRM.4 KQRM.4 O7RM.4 UGRM.6 WXRM.1 XYRM.4 Z6RM.1 "
        "ZFRM.4 ZGRM.1 ZSRM.1 ZTRM.1"
    ),
    "Left massage intensity up": "IIRM.11",
    "Leg comfort": "AYRM.11",
    "Legs up": "ACRM.6 ADRM.6",
    "Leisure": "BLRM.1 BNRM.1",
    "Light": "GVRM.13",
    "Light on": "HERM.16 P2RM.16 ZRA0.16",
    "Listening": "CERM.1 ZDRM.1",
    "Lock": "FGRM.1 FMRM.2 FNRM.5 GDRM.2 K5RM.1 KBRM.2 KCRM.2",
    "Lounge": "GVRM.6 MMRM.3 ZRA2.8",
    "Lower leg down": "GXRM.20 KXRM.18",
    "Lower leg up": "GXRM.17 KXRM.15",
    "Lull to sleep": "LQRM.4",
    "Lumbar 1 down": "GARM.5",
    "Lumbar 1 up": "GARM.2",
    "Lumbar 2 down": "GARM.6",
    "Lumbar 2 up": "GARM.3",
    "Lumbar down": (
        "A1RM.12 AARM.10 BDRM.8 BDRM.12 C4RM.6 CARM.6 CARM.9 CLRM.3 CPRM.12 CURM.13 CWRM.6 "
        "CZRM.12 D4RM.3 DCRM.8 DKRM.14 E7RM.9 E8RM.9 EDRM.9 EMRM.14 ENRM.9 EVRM.5 EXRM.6 F1RM.9 "
        "F4RM.14 F7RM.9 F9RM.15 FERM.6 FFRM.15 FGRM.14 FPRM.6 FQRM.9 FTRM.6 FZRM.13 GGRM.8 GKRM.5 "
        "H2RM.12 H3RM.8 H7RM.8 HDRM.9 HLRM.9 HPRM.18 HRRM.9 HVRM.6 HWRM.10 HXRM.15 HYRM.19 J3RM.6 "
        "J9RM.12 JKRM.9 JLRM.9 K5RM.14 K8RM.9 KERM.11 KFRM.8 KGRM.14 L9RM.9 LFRM.3 LGRM.6 M5RM.17 "
        "TERM.7 U5RM.7 UHRM.8 UHRM.12 UNRM.8 URRM.6 V0RM.8 VERM.3 VFRM.11 VIRM.8 VPRM.8 VTRM.11 "
        "VURM.11 W3RM.8 WARM.8 WBRM.8 WCRM.8 WSRM.12 X9RM.18 XMRM.7 XPRM.12 YARM.6 YIRM.6 YMRM.6 "
        "YORM.6 YPRM.6 Z9RM.8 ZLRM.12 ZMRM.6 ZORM.6 ZR50.18"
    ),
    "Lumbar massage intensity up": "EVRM.12",
    "Lumbar up": (
        "A1RM.9 AARM.8 BDRM.5 BDRM.10 C4RM.4 CARM.4 CARM.7 CLRM.1 CPRM.9 CURM.10 CWRM.4 CZRM.10 "
        "D4RM.1 DCRM.5 DKRM.13 E7RM.6 E8RM.7 EDRM.7 EMRM.11 ENRM.7 EVRM.2 EXRM.4 F1RM.7 F4RM.11 "
        "F7RM.7 F9RM.13 FERM.4 FFRM.12 FGRM.11 FPRM.4 FQRM.7 FTRM.4 FZRM.10 GGRM.5 GKRM.2 H2RM.10 "
        "H3RM.5 H7RM.5 HDRM.7 HLRM.7 HPRM.15 HRRM.7 HVRM.4 HWRM.8 HXRM.12 HYRM.16 J3RM.4 J9RM.10 "
        "JKRM.7 JLRM.7 K5RM.11 K8RM.7 KERM.10 KFRM.5 KGRM.11 L9RM.7 LFRM.1 LGRM.4 M5RM.14 TERM.3 "
        "U5RM.3 UHRM.5 UHRM.10 URRM.4 V0RM.5 VERM.1 VFRM.10 VIRM.5 VPRM.7 VTRM.10 VURM.10 W3RM.5 "
        "WARM.5 WBRM.5 WCRM.5 WSRM.10 X9RM.15 XMRM.3 XPRM.10 YARM.3 YIRM.4 YMRM.4 YORM.4 YPRM.4 "
        "Z9RM.5 ZLRM.10 ZMRM.4 ZORM.4 ZR50.15"
    ),
    "Massage intensity": "L3RM.15 LCRM.15",
    "Massage intensity 2": "R2RM.23",
    "Massage intensity up": "B8RM.7",
    "Massage mode": "O0RM.18",
    "Massage mode or on": "DCRM.17 KFRM.17 O2RM.17 U1RM.17 U3RM.20 UKRM.17 UZRM.17 YWRM.17",
    "Massage mode or timer": "YMRM.14 YPRM.15",
    "Massage off": (
        "A9RM.14 BERM.17 BZRM.14 CORM.16 D2RM.17 D4RM.20 DARM.14 GVRM.16 IARM.15 IORM.11 LFRM.17 "
        "M3RM.17 MRRM.17 ONRM.9 R2RM.20 R5RM.17 T5RM.14 U1RM.14 U2RM.14 ULRM.17 VDRM.15 VERM.17 "
        "VORM.17 W2RM.17 Y3RM.15"
    ),
    "Massage off or last setting": "XHRM.19 XIRM.19 ZR51.22",
    "Massage on/off": (
        "A0RM.16 A1RM.16 CJRM.15 FJRM.5 HCRM.16 HCRM.18 I1RM.22 IBRM.19 IERM.18 IGRM.17 O6RM.16 "
        "O6RM.18 OMRM.16 OMRM.18 OURM.3 OWRM.7 P6RM.15 TCRM.16 TERM.24 U5RM.24 VBRM.18 VKRM.18 "
        "VLRM.18 VTRM.19 VURM.19 VVRM.16 VWRM.16 VXRM.18 VZRM.15 WHRM.15 WNRM.22 WXRM.22 X2RM.7 "
        "X7RM.19 XERM.16 XMRM.24 XWRM.12 ZARM.16 ZGRM.22 ZSRM.16 ZTRM.12 ZURM.16"
    ),
    "Massage timer": "AERM.19 ALRM.19 F9RM.17 FRRM.17 HARM.18 HBRM.19 JMRM.22 KMRM.17 Z2RM.17",
    "Massage timer 15 minutes": (
        "APRM.26 BERM.22 C2RM.32 MLRM.17 O0RM.20 OTRM.20 OYRM.20 UARM.15 UBRM.15 UJRM.15 YGRM.26"
    ),
    "Massage timer 2 hours": "D0RM.17",
    "Massage timer 3 hours": "D0RM.18",
    "Massage timer 30 minutes": (
        "APRM.27 C2RM.34 ILRM.6 MLRM.19 OYRM.22 UARM.18 UBRM.18 UJRM.18 YGRM.27"
    ),
    "Massage timer 5 hours": "D0RM.19",
    "Massage timer on/off": (
        "AYRM.17 CGRM.20 CIRM.16 DERM.20 DJRM.16 DKRM.16 DLRM.16 E5RM.16 EVRM.16 EWRM.16 F7RM.20 "
        "FDRM.16 G7RM.16 GJRM.16 JWRM.18 KBRM.19 KCRM.19 L3RM.16 LCRM.16 O8RM.16 OARM.17"
    ),
    "Massage timer or off": (
        "AFRM.19 AGRM.19 AHRM.12 AMRM.19 ANRM.19 AURM.17 AWRM.4 AXRM.4 B4RM.17 BDRM.17 BHRM.18 "
        "BIRM.19 BLRM.17 BNRM.17 BORM.17 BURM.22 C4RM.20 C5RM.20 CARM.20 CBRM.17 CLRM.16 CMRM.17 "
        "CSRM.17 CTRM.17 CURM.17 CWRM.16 CYRM.17 CZRM.17 DCRM.14 DFRM.17 DIRM.23 DWRM.21 DZRM.20 "
        "E1RM.19 E9RM.20 EDRM.19 EMRM.21 EORM.20 ESRM.17 ETRM.17 EXRM.20 F0RM.19 F1RM.20 F3RM.20 "
        "F4RM.19 F5RM.23 FARM.20 FCRM.15 FERM.15 FGRM.18 FHRM.21 FIRM.17 FKRM.20 FMRM.19 FNRM.22 "
        "FPRM.17 FQRM.20 FTRM.21 FZRM.17 G3RM.17 G9RM.21 GARM.19 GCRM.17 GDRM.19 GERM.19 GFRM.19 "
        "GGRM.19 GHRM.23 GKRM.19 GORM.21 GSRM.25 GTRM.20 GYRM.20 H2RM.17 H5RM.20 H7RM.17 H8RM.17 "
        "HLRM.21 HMRM.19 HNRM.17 HPRM.17 HQRM.17 HRRM.21 HTRM.17 HVRM.21 HWRM.22 HXRM.22 J9RM.17 "
        "JBRM.18 JGRM.20 JKRM.20 JLRM.20 JNRM.20 JPRM.4 JRRM.12 JSRM.16 K5RM.20 K6RM.21 KERM.17 "
        "KFRM.14 KGRM.21 KPRM.20 KVRM.17 L9RM.20 LGRM.20 LQRM.19 MMRM.16 O1RM.17 O2RM.14 O3RM.17 "
        "O5RM.17 O7RM.17 O9RM.17 OPRM.17 OQRM.17 ORRM.17 OSRM.17 OXRM.17 OZRM.17 P0RM.17 P4RM.17 "
        "T7RM.20 T9RM.17 TARM.17 TDRM.20 U3RM.17 UFRM.17 UGRM.17 UKRM.14 UNRM.17 URRM.20 UTRM.20 "
        "UVRM.17 UYRM.20 UZRM.14 V0RM.19 V2RM.17 V4RM.17 V8RM.17 VCRM.17 VFRM.17 VRRM.19 VSRM.20 "
        "VYRM.17 W0RM.17 W3RM.19 WARM.17 WBRM.17 WCRM.17 WDRM.17 WERM.17 WJRM.20 WKRM.20 WSRM.17 "
        "X0RM.17 XCRM.19 XFRM.19 XJRM.17 XKRM.17 XLRM.19 XPRM.16 XQRM.11 XSRM.16 XTRM.16 XYRM.17 "
        "XZRM.17 Y8RM.20 YARM.16 YERM.20 YHRM.17 YIRM.21 YJRM.17 YORM.21 YWRM.14 YZRM.23 Z3RM.16 "
        "Z4RM.17 Z5RM.17 Z8RM.17 ZFRM.17 ZMRM.19 ZORM.19"
    ),
    "Massage timer or on": "A3RM.14 FCRM.13 UERM.17 UHRM.17",
    "Massage type": "AARM.13 XHRM.21 XIRM.21 ZR51.24",
    "Media": "UMRM.1",
    "Memory": "W7RM.7 WPRM.9",
    "Memory A": "MMRM.11 R2RM.11",
    "Memory B": "MMRM.13 R2RM.13",
    "Movie": (
        "CIRM.1 CXRM.4 DBRM.9 DDRM.11 DERM.4 DLRM.14 DNRM.4 DQRM.8 EIRM.12 EWRM.14 F8RM.1 FDRM.14 "
        "FFRM.14 G5RM.8 G6RM.7 GJRM.4 H9RM.9 HNRM.4 KMRM.1 L3RM.14 LCRM.14 LQRM.12 LRRM.6 LSRM.6 "
        "WLRM.10 Y4RM.10 YRRM.6"
    ),
    "Neck down": "YPRM.5 YSRM.3 YURM.3",
    "Neck up": "YPRM.2 YSRM.1 YURM.1",
    "Night light": "CXRM.9 DQRM.13 E5RM.1 JWRM.17 X9RM.17",
    "Nursing": "G5RM.15 G6RM.15 H9RM.14 HNRM.11",
    "Nursing (memory 2)": "U0RM.11 UZRM.11",
    "One-touch down": "OURM.2",
    "One-touch up": "OURM.1",
    "Pillow back": (
        "AXRM.15 BGRM.14 BIRM.14 CZRM.8 E1RM.14 EDRM.14 GGRM.7 GXRM.15 HWRM.15 J9RM.8 JDRM.13 "
        "JERM.6 JFRM.13 JPRM.15 KXRM.13 KYRM.3 M3RM.5 MRRM.5 O1RM.8 UERM.5 V2RM.8 V8RM.8 VIRM.4 "
        "X4RM.12 XVRM.15 XZRM.8 YTRM.6 YVRM.6 ZR50.13"
    ),
    "Pillow down": (
        "A0RM.5 A1RM.5 AARM.12 ABRM.4 ACRM.5 ADRM.5 AERM.14 AGRM.20 AIRM.11 ALRM.14 ANRM.20 "
        "BERM.10 BIRM.9 C2RM.13 C4RM.9 CARM.3 CLRM.6 CPRM.5 CQRM.5 CTRM.13 CURM.18 DPRM.8 EORM.9 "
        "EXRM.9 F0RM.6 FHRM.9 FTRM.9 GARM.18 GKRM.6 GPRM.9 GZRM.9 H2RM.8 H3RM.12 HBRM.14 HPRM.13 "
        "HVRM.3 HYRM.17 I4RM.8 I5RM.13 IGRM.5 J3RM.9 JNRM.9 KPRM.9 LGRM.9 O8RM.6 T2RM.6 TERM.5 "
        "U5RM.5 U9RM.8 UARM.8 URRM.9 V0RM.12 V2RM.12 V7RM.8 VSRM.9 VURM.2 VVRM.5 WBRM.12 WCRM.12 "
        "WJRM.9 WNRM.4 X9RM.16 XCRM.6 XLRM.6 XMRM.5 XPRM.8 XTRM.6 Y6RM.6 YARM.4 YIRM.9 YORM.9 "
        "Z3RM.3 ZARM.5 ZIRM.14 ZKRM.8 ZLRM.8 ZR51.18"
    ),
    "Pillow forward": (
        "AXRM.13 BGRM.11 BIRM.11 CZRM.5 E1RM.11 EDRM.11 GGRM.4 GXRM.12 HWRM.12 J9RM.5 JDRM.10 "
        "JERM.4 JFRM.10 JPRM.13 KXRM.10 KYRM.1 M3RM.8 MRRM.8 O1RM.5 UERM.8 V2RM.5 V8RM.5 VIRM.7 "
        "X4RM.10 XVRM.13 XZRM.5 YTRM.4 YVRM.4 ZR50.16"
    ),
    "Pillow up": (
        "A0RM.2 A1RM.2 AARM.9 ABRM.3 ACRM.2 ADRM.2 AERM.12 AGRM.18 AIRM.8 ALRM.12 ANRM.18 BERM.7 "
        "BIRM.7 C2RM.8 C4RM.7 CARM.1 CLRM.4 CPRM.2 CQRM.2 CTRM.10 CURM.15 DPRM.5 EORM.7 EXRM.7 "
        "F0RM.4 FHRM.7 FTRM.7 GARM.17 GKRM.3 GPRM.7 GZRM.6 H2RM.5 H3RM.10 HBRM.11 HPRM.10 HVRM.1 "
        "HYRM.14 I4RM.5 I5RM.10 IGRM.2 J3RM.7 JNRM.7 KPRM.7 LGRM.7 O8RM.4 T2RM.5 TERM.1 U5RM.1 "
        "U9RM.5 UARM.5 URRM.7 V0RM.10 V2RM.10 V7RM.5 VSRM.7 VURM.1 VVRM.2 WBRM.10 WCRM.10 WJRM.7 "
        "WNRM.1 X9RM.13 XCRM.4 XLRM.4 XMRM.1 XPRM.5 XTRM.4 Y6RM.4 YARM.1 YIRM.7 YORM.7 Z3RM.1 "
        "ZARM.2 ZIRM.11 ZKRM.5 ZLRM.5 ZR51.15"
    ),
    "Position 1": "HCRM.1 O6RM.1 OMRM.1 ONRM.1 OORM.1 R6RM.1 THRM.1",
    "Position 2": "HCRM.2 O6RM.3 OMRM.2 ONRM.2 OORM.3 R6RM.2 THRM.2",
    "Position 3": "HCRM.3 O6RM.2 OMRM.3 ONRM.3 OORM.2 R6RM.3 THRM.3",
    "Position P": "HCRM.11 O6RM.11 OMRM.11 OORM.8",
    "Position P.T.": "HERM.14 P2RM.14",
    "Pre-sleep": "XMRM.10",
    "Pressure relief": "BNRM.12 JRRM.4 ZRA2.12",
    "Program": "ONRM.4 THRM.4",
    "Reading": (
        "AORM.6 CERM.3 CIRM.4 CMRM.10 DDRM.12 DERM.7 EIRM.10 ETRM.2 F8RM.9 F9RM.7 H8RM.1 LQRM.15 "
        "LRRM.14 LSRM.9 O3RM.1 O5RM.1 O9RM.1 UZRM.15 WJRM.4 WLRM.11 X6RM.10 X7RM.4 X9RM.4 XKRM.1 "
        "XVRM.4 YXRM.6 Z2RM.2 Z8RM.1 ZDRM.3"
    ),
    "Reading or gaming": "YMRM.16 YPRM.17",
    "Recliner": "G5RM.9 G6RM.9",
    "Relax": "BLRM.3 BNRM.3 JRRM.11 M5RM.3 ZRA2.11",
    "Release mode": "APRM.1 AQRM.2 BRRM.1 C2RM.2 C9RM.1 YFRM.2 YGRM.1",
    "Rest": "UIRM.7",
    "Right foot down": "AHRM.16 ZTRM.16",
    "Right foot up": "AHRM.13 ZTRM.13",
    "Right head down": (
        "A9RM.6 AHRM.6 CDRM.9 CGRM.14 DARM.6 JWRM.9 KQRM.9 O7RM.9 UGRM.7 WXRM.6 XYRM.9 Z6RM.6 "
        "ZFRM.9 ZGRM.6 ZSRM.6 ZTRM.6"
    ),
    "Right head up": (
        "A9RM.3 AHRM.3 CDRM.6 CGRM.12 DARM.3 JWRM.6 KQRM.6 O7RM.6 UGRM.4 WXRM.3 XYRM.6 Z6RM.3 "
        "ZFRM.6 ZGRM.3 ZSRM.3 ZTRM.3"
    ),
    "Right massage intensity up": "IIRM.13",
    "S-shape comfort": "AYRM.3",
    "Save memory A": "MMRM.12 R2RM.12",
    "Save memory B": "MMRM.14 R2RM.14",
    "Save reading": "FIRM.1 FRRM.1",
    "Save recline": "FIRM.3",
    "Save relax": "FRRM.3",
    "Seat down": "C2RM.14 U9RM.12",
    "Seat up": "C2RM.9 U9RM.10",
    "Selected motor down": "U3RM.8",
    "Selected motor up": "U3RM.5",
    "Side sleep": "ADRM.21 GCRM.3 H2RM.3 JGRM.4 JHRM.5",
    "Sleep": "L8RM.8 XBRM.7",
    "Sleep aid": "BNRM.2 JRRM.2 ZRA2.10",
    "Sofa": "WPRM.7 WQRM.4",
    "Soothing": "E5RM.2 JWRM.1",
    "Spine relief": "BFRM.6 BGRM.6 BHRM.6 BIRM.6 KNRM.6",
    "Spine-care get-up": "YMRM.1 YNRM.1 YPRM.1",
    "Spine-care massage 15 minutes": "E5RM.12 JWRM.11",
    "Squeeze": "OARM.10",
    "Stomach sleep": "ADRM.22",
    "Stop": "LMRM.2 ZVRM.10",
    "Stop or lock": "VPRM.18",
    "Stretch": "BLRM.12",
    "Synced bed operation": "APRM.2 AQRM.1 BRRM.2 C2RM.3 C9RM.2 YFRM.1 YGRM.2",
    "TV": "GVRM.3 MMRM.2 WYRM.5",
    "TV (memory 1)": "U0RM.10 UZRM.10",
    "TV or reading": (
        "ACRM.4 ADRM.4 AERM.4 AFRM.4 AGRM.4 FZRM.2 M5RM.1 XFRM.4 XHRM.4 XIRM.4 XSRM.4 ZMRM.2 "
        "ZWRM.2"
    ),
    "Thigh down": "CBRM.8 GXRM.10 JDRM.8 JERM.11 JFRM.8 KXRM.8 KYRM.9 T1RM.15",
    "Thigh up": "CBRM.5 GXRM.8 JDRM.6 JERM.9 JFRM.6 KXRM.6 KYRM.7 T1RM.13",
    "Tilt": "U3RM.2",
    "Tilt back": "GFRM.8 I8RM.3 ICRM.3 V9RM.8 VDRM.8 VLRM.6 VMRM.8 VNRM.8 VPRM.6 WIRM.8 ZR11.8",
    "Tilt down": (
        "BLRM.8 C2RM.15 D4RM.8 EFRM.3 I0RM.8 KERM.8 LFRM.8 UBRM.8 VCRM.8 VERM.8 VFRM.8 VORM.3 "
        "VTRM.8 X0RM.8 Y3RM.11"
    ),
    "Tilt foot end down": (
        "CJRM.11 CKRM.12 DYRM.2 ORRM.12 P6RM.11 VRRM.12 VZRM.14 WHRM.14 WTRM.12 XWRM.16"
    ),
    "Tilt foot end up": (
        "BORM.3 CJRM.8 CKRM.9 DYRM.1 E1RM.9 P6RM.8 VZRM.11 WHRM.11 WTRM.9 XWRM.13 ZR80.9 ZRA0.15"
    ),
    "Tilt forward": (
        "GFRM.5 I8RM.1 ICRM.1 V9RM.5 VDRM.5 VLRM.4 VMRM.5 VNRM.5 VPRM.4 WIRM.5 ZR11.5"
    ),
    "Tilt head end down": (
        "AARM.5 CJRM.5 CKRM.10 FKRM.9 FQRM.6 O5RM.12 ORRM.3 P6RM.5 VRRM.3 VZRM.8 W9RM.5 WHRM.8 "
        "WTRM.10 XWRM.14 Z3RM.6 ZRI0.8"
    ),
    "Tilt head end up": (
        "AARM.2 BORM.1 CJRM.2 CKRM.7 E1RM.7 FKRM.7 FQRM.4 O5RM.10 ORRM.1 ORRM.10 P6RM.2 VRRM.1 "
        "VRRM.10 VZRM.5 W9RM.2 WHRM.5 WTRM.7 XWRM.11 Z3RM.4 ZR80.10 ZRA0.13 ZRI0.5"
    ),
    "Tilt head end up, one touch": "YIRM.11 YORM.11",
    "Tilt up": (
        "BLRM.5 C2RM.10 D4RM.5 EFRM.1 I0RM.5 KERM.5 LFRM.5 UBRM.5 VCRM.5 VERM.5 VFRM.5 VORM.1 "
        "VTRM.5 X0RM.5 Y3RM.10"
    ),
    "True zero gravity": "U3RM.1 ZR40.2",
    "Turn left": "XXRM.6 ZVRM.6",
    "Turn right": "XXRM.5 ZVRM.5",
    "Turning 30/45 minutes": "ZVRM.8",
    "Wake up": "CMRM.11 LQRM.3 XFRM.6 XGRM.9 XLRM.5",
    "Wave massage": "APRM.23 C2RM.29 C9RM.25 WDRM.16 WERM.16 YGRM.23",
    "Whole bed down": (
        "B4RM.8 B9RM.6 BMRM.8 BORM.8 BYRM.6 CJRM.9 CKRM.11 CNRM.6 E4RM.10 E7RM.10 FLRM.6 GBRM.9 "
        "GORM.8 HERM.12 O5RM.8 ORRM.8 P2RM.12 P6RM.9 VRRM.8 VZRM.9 WHRM.9 WTRM.11 XORM.8 XWRM.5 "
        "ZR70.8 ZR80.8 ZRA0.12"
    ),
    "Whole bed up": (
        "B4RM.5 B9RM.5 BMRM.5 BORM.5 BYRM.5 CJRM.7 CKRM.8 CNRM.4 E4RM.8 E7RM.8 FLRM.4 GBRM.6 "
        "GORM.6 HERM.10 O5RM.5 ORRM.5 P2RM.10 P6RM.7 VRRM.5 VZRM.7 WHRM.7 WTRM.8 XORM.7 XWRM.2 "
        "ZR70.7 ZR80.7 ZRA0.10"
    ),
    "Yoga": (
        "BLRM.2 CXRM.6 DBRM.7 DDRM.10 DERM.9 DFRM.10 DGRM.4 DJRM.4 DKRM.4 DLRM.4 DQRM.10 EVRM.4 "
        "EWRM.4 F8RM.3 FDRM.4 FFRM.4 G7RM.4 H9RM.6 JSRM.4 L3RM.4 LCRM.4 LQRM.16 LRRM.11 OARM.12 "
        "U0RM.2 UZRM.2 WLRM.9 X5RM.12"
    ),
    "Zero gravity": "C7RM.2 GVRM.7 M9RM.5 ZNRM.2 ZRRM.2",
    "Zero gravity down": "M5RM.8 T0RM.6 TZRM.6 U2RM.8",
    "Zero gravity up": "M5RM.5 T0RM.5 TZRM.5 U2RM.5",
    "Zone 1 firmer": "E6RM.1",
    "Zone 1 softer": "E6RM.3",
    "Zone 2 firmer": "E6RM.4",
    "Zone 2 softer": "E6RM.6",
    "Zone 3 firmer": "E6RM.7",
    "Zone 3 softer": "E6RM.9",
    "Zone 4 firmer": "E6RM.15",
    "Zone 4 softer": "E6RM.17",
}


# The keys whose released name says something else than the picture, as ``<remote>.<key>.<code>``.
# The apps with a catalog of their own number the keys differently, so they look a key up by code.
# A motor key is here with its other direction, and one of two heads with all other motors.
CORRECTED: Final = (
    "A6RM.6.45 A9RM.14.5F ABRM.2.2E ACRM.6.59 ADRM.6.59 AERM.13.91 ALRM.13.91 APRM.1.21 APRM.2.23 "
    "APRM.3.22 APRM.26.5F APRM.27.63 AQRM.1.23 AQRM.2.21 AQRM.3.22 B8RM.3.25 BERM.17.47 BERM.22.5F "
    "BLRM.11.2F BLRM.12.31 BNRM.11.2F BORM.1.21 BORM.3.22 BRRM.1.21 BRRM.2.23 BRRM.3.22 C2RM.2.21 "
    "C2RM.3.23 C2RM.4.22 C2RM.32.5F C2RM.34.63 C6RM.1.24 C6RM.2.3F C6RM.3.25 C6RM.4.40 C6RM.5.26 "
    "C6RM.6.27 C9RM.1.21 C9RM.2.23 C9RM.3.22 CERM.1.2E CERM.15.31 D0RM.17.5F D0RM.18.63 D0RM.19.61 "
    "D2RM.17.5F D4RM.20.5F DARM.1.24 DARM.2.3F DARM.3.26 DARM.4.25 DARM.5.40 DARM.6.27 DARM.14.5F "
    "DJRM.2.2E DJRM.6.3D DKRM.2.2E DKRM.6.3D DLRM.2.2E DLRM.6.3D DYRM.1.21 DYRM.2.22 E5RM.2.58 "
    "EVRM.2.3F EVRM.5.40 EVRM.6.3D EWRM.2.2E EWRM.6.3D EZRM.1.24 EZRM.2.26 EZRM.3.25 EZRM.4.27 "
    "F4RM.7.D6 F8RM.5.31 FDRM.2.2E FDRM.6.3D FFRM.2.2E FFRM.6.3D FGRM.6.D6 FIRM.3.F7 FMRM.7.D6 "
    "FNRM.10.D6 FRRM.3.F7 G5RM.9.59 G6RM.9.59 GVRM.4.31 GVRM.8.32 HCRM.1.21 HCRM.2.23 HCRM.3.22 "
    "HERM.14.46 IARM.15.5F ILRM.6.90 IORM.11.5F JSRM.6.3D JWRM.1.58 L3RM.6.3D LCRM.6.3D LFRM.17.5F "
    "LMRM.2.47 LNRM.1.24 LNRM.3.25 LNRM.4.26 LNRM.6.27 M9RM.2.25 MLRM.17.5F MLRM.19.63 O0RM.20.5F "
    "O6RM.1.58 O6RM.2.59 O6RM.3.45 O7RM.4.24 O7RM.5.3F O7RM.6.26 O7RM.7.25 O7RM.8.40 O7RM.9.27 "
    "OARM.10.2E OARM.12.31 OMRM.1.58 OMRM.2.59 OMRM.3.45 ONRM.2.59 ONRM.3.58 ONRM.4.45 ONRM.9.5F "
    "OORM.1.21 OORM.2.23 OORM.3.22 OTRM.20.5F OWRM.3.22 OWRM.6.21 OYRM.20.5F OYRM.22.63 P2RM.14.46 "
    "R2RM.20.5F T5RM.14.5F THRM.1.31 THRM.2.59 THRM.3.58 THRM.4.45 U0RM.12.30 U3RM.2.58 U3RM.12.6B "
    "UARM.15.5F UARM.18.63 UBRM.15.5F UBRM.18.63 UGRM.4.24 UGRM.5.3F UGRM.6.26 UGRM.7.25 UGRM.8.40 "
    "UGRM.9.27 UJRM.15.5F UJRM.18.63 ULRM.17.5F UYRM.6.3B UZRM.12.30 VDRM.15.5F VERM.17.5F VORM.17.5F "
    "VPRM.18.5E VRRM.2.2E VURM.14.4C VURM.16.4E VVRM.11.4C VVRM.13.4E VWRM.11.4C VWRM.13.4E "
    "VYRM.11.3B W7RM.7.31 WPRM.8.2F WPRM.9.58 WQRM.5.45 WXRM.1.24 WXRM.2.3F WXRM.3.26 WXRM.4.25 "
    "WXRM.5.40 WXRM.6.27 WYRM.1.58 WYRM.5.21 X0RM.12.30 XFRM.6.3D XGRM.9.3D XLRM.5.3D XWRM.2.29 "
    "XWRM.5.2A Y3RM.15.5F YFRM.1.23 YFRM.2.21 YFRM.3.22 YGRM.1.21 YGRM.2.23 YGRM.3.22 YGRM.26.5F "
    "YGRM.27.63 YIRM.11.3D YMRM.1.3D YNRM.1.3D YORM.11.3D YPRM.1.3D Z6RM.1.24 Z6RM.2.3F Z6RM.3.26 "
    "Z6RM.4.25 Z6RM.5.40 Z6RM.6.27 ZDRM.1.2E ZORM.2.96 ZORM.5.97 ZRRM.7.24 ZRRM.8.26 ZRRM.9.25 "
    "ZRRM.10.27 ZRRM.11.3F ZRRM.12.40 ZSRM.1.24 ZSRM.2.3F ZSRM.3.26 ZSRM.4.25 ZSRM.5.40 ZSRM.6.27 "
    "ZTRM.1.24 ZTRM.3.26 ZTRM.4.25 ZTRM.6.27 ZTRM.11.3F ZTRM.13.41 ZTRM.14.40 ZTRM.16.42 ZVRM.10.5E"
)

# Those of them that an app with words of its own keeps as it is. SleepMor and Longlife, the two
# such apps that lay each remote out by itself, agree with the pictures on the other keys. On
# these they say something else or nothing, or the usual name already says what the picture shows.
PICTURES_ONLY: Final = (
    "A6RM.6.45 ABRM.2.2E AERM.13.91 ALRM.13.91 CERM.1.2E CERM.15.31 D0RM.17.5F D0RM.18.63 "
    "D0RM.19.61 F8RM.5.31 GVRM.4.31 GVRM.8.32 LMRM.2.47 LNRM.1.24 LNRM.3.25 LNRM.4.26 LNRM.6.27 O6RM.2.59 O6RM.3.45 "
    "OARM.10.2E OARM.12.31 U0RM.12.30 UYRM.6.3B VPRM.18.5E VURM.14.4C VURM.16.4E VVRM.11.4C "
    "VVRM.13.4E VWRM.11.4C VWRM.13.4E VYRM.11.3B W7RM.7.31 WPRM.9.58 WYRM.1.58 WYRM.5.21 "
    "XFRM.6.3D XGRM.9.3D XLRM.5.3D XWRM.2.29 XWRM.5.2A YIRM.11.3D YORM.11.3D ZDRM.1.2E ZVRM.10.5E"
)

# What the 3F/40 motor and the 41/42 motor of a remote move, for the apps that list every remote in
# the same words. They call the first Lumbar and the second Pillow, or the other way round, on
# remotes whose picture shows another part. Left out are the remotes on which the apps' pictures
# contradict each other. BBRN, MCRM and PLRN go by the name of the picture in the apps.
MOTORS: Final[dict[tuple[str, str], str]] = {
    ("Pillow", "Lumbar"): (
        "BBRN C4RM CPRM CURM CZRM H2RM H3RM HPRM J3RM J9RM TERM U5RM URRM VIRM VURM X9RM XMRM XPRM "
        "YARM YIRM YORM ZLRM ZR50"
    ),
    ("Pillow", ""): (
        "BGRM CQRM CTRM DPRM EORM F0RM GPRM GZRM HBRM I4RM IGRM JDRM JERM JNRM KPRM KYRM M3RM MCRM "
        "MRRM O1RM O8RM PLRN UARM UERM V7RM V8RM VSRM VVRM WJRM WNRM X4RM XCRM XLRM XTRM XZRM Y6RM "
        "YVRM ZARM ZIRM ZKRM ZR51"
    ),
    ("Pillow 2", "Pillow"): "BIRM",
    ("Pillow", "Back"): "BERM I5RM",
    ("Pillow", "Lower leg"): "GXRM KXRM",
    ("Pillow", "Seat"): "C2RM U9RM",
    ("Lumbar", "Lumbar 2"): "BDRM UHRM",
    ("", "Lumbar"): "JKRM",
    ("Tilt", "Lumbar"): "D4RM VERM VFRM VPRM VTRM",
    ("Tilt", ""): (
        "BLRM EFRM GFRM I0RM I8RM ICRM UBRM V9RM VCRM VDRM VLRM VMRM VNRM WIRM X0RM Y3RM ZR11"
    ),
    ("Tilt head end", "Tilt foot end"): "CJRM CKRM P6RM VZRM WHRM WTRM XWRM",
    ("Tilt head end", ""): "FKRM W9RM",
    ("Neck", "Lumbar"): "YPRM",
    ("Neck", ""): "YURM",
    ("Right head", "Right foot"): "AHRM",
    ("Right head", ""): "CDRM CGRM KQRM XYRM ZFRM ZGRM",
    ("Whole bed", ""): "BMRM XORM",
}


@cache
def _drawn() -> dict[tuple[str, int], str]:
    drawn = {}
    for name, keys in DRAWN.items():
        for key in keys.split():
            layout, _, node = key.partition(".")
            drawn[layout, int(node)] = name
    return drawn


def drawn_name(layout: str, node: int, code: int | None) -> str | None:
    """The name of a remote's key: what it shows, else what its code usually shows."""
    return _drawn().get((layout, node)) or (CODE_NAMES.get(code) if code is not None else None)


@cache
def motor_names(layout: str) -> dict[int, str]:
    """What the keys of ``MOTORS`` move on a remote, by code."""
    names: dict[int, str] = {}
    for parts, layouts in MOTORS.items():
        if layout not in layouts.split():
            continue
        # BERM raises its second motor with a key of its own.
        second_motor = (0x44, 0x42) if layout == "BERM" else (0x41, 0x42)
        for part, codes in zip(parts, ((0x3F, 0x40), second_motor), strict=True):
            name, second = part.removesuffix(" 2"), " 2" if part.endswith(" 2") else ""
            if name:
                names |= {code: f"{name} {way}{second}" for code, way in zip(codes, ("up", "down"), strict=True)}
    return names


@cache
def corrected_names(layout: str, *, words: bool = False) -> dict[int, str]:
    """What the ``CORRECTED`` keys of a remote show, by the code they send.

    ``words`` is for an app with words of its own. It keeps some keys, and has to correct its motors.
    """
    kept = PICTURES_ONLY.split() if words else ()
    keys = [
        key.split(".")
        for key in CORRECTED.split()
        if key.startswith(f"{layout}.") and key not in kept
    ]
    codes = {int(key[2], 16): int(key[1]) for key in keys}
    names: dict[int, str] = {}
    # Of two keys with one picture, the one with the usual code keeps the plain name.
    for code in sorted(codes, key=lambda c: ((layout, codes[c]) in _drawn(), codes[c])):
        name = drawn_name(layout, codes[code], code)
        assert name is not None
        if name == "Legs up":
            name = "Legs up position"  # A pair has "Legs up" as its legs motor's button.
        names[code] = f"{name} 2" if name in names.values() else name
    return names | motor_names(layout) if words else names
