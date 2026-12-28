"""Genesis Control's remotes: what this iPhone app has of its own.

It is another build of the apps in ``richmat_page_apps.py``, from the same maker, and most
of its remotes have the same keys. This file holds the others. ``PAGES`` lists whole
remotes, ``CHANGES`` the keys one draws differently, both in this notation:

- ``45`` is sent once, ``^24`` is repeated while held.
- ``2E/2B`` is a tap, and another code after a hold; ``-/84`` has only the hold.
- ``2E+2B`` saves once the remote's MEM or SET key was pressed.
- ``4C=32`` sends another code on a one-byte connection, ``2E/2B=42/43`` two.
- ``CHANGES`` puts the key's number in the shared catalog first. ``-16`` has no such key.

``NAMES`` lists the keys whose picture shows something else than ``richmat_drawn_names.py``
says, as ``<remote>.<key>``. Read from the app's own pictures. Edited by hand.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

# Remotes OHKAWA has and this app cannot open.
ABSENT: Final = "DQRM DZRM EFRM JKRM LFRM P0RM T7RM UXRM"
# Remotes OHKAWA lacks, from the shared catalogs.
MORE: Final = (
    "A0RN A2RN A3RN A4RN A5RN A6RN A9RN AARN ABRN AIRN AJRN APRN AQRN ASRN AURN LDRM LURM LVRM LWRM "
    "LXRM LYRM LZRM"
)
# Codes whose page has the keys and pictures of another remote.
COPIES: Final[Mapping[str, str]] = {
    "200I": "A8RM",
    "200U": "A0RM",
    "208A": "A8RM",
    "400I": "A0RM",
    "800I": "A1RM",
    "A1RN": "C5RM",
    "AGRN": "A2RN",
    "AHRN": "A3RN",
    "B6RU": "B6RM",
    "EHRM": "LDRM",
    "FC20": "A8RM",
    "JTRM": "LGRM",
    "JURM": "HZRM",
    "K4RM": "VHRM",
    "KRRM": "EXRM",
    "L6RM": "WVRM",
    "LBRM": "UWRM",
    "LERM": "LGRM",
    "LKRM": "CYRM",
}
PAGES: Final[Mapping[str, str]] = {
    "0000": "^DC ^DD",
    "CFRM": "^3F ^41 ^71 ^40 ^42 ^72 ^24 ^26 31 ^25 ^27 4C 2E/2B 4E 5F 63 61 48 5E 3C",
    "GLRM": (
        "^41 58/64 D4 ^42 59/65 D5 3C/75 D8 D6 ^24 2E/2B ^26 ^25 31 ^27 46/69 45/66 5E 4C 48 4E 5F 63 "
        "61"
    ),
    "J8RM": "3C/75 2E/2B ^3F ^40 ^41 ^42 ^24 ^26 31 ^25 ^27",
    "K3RM": "^24 ^26 31 ^27 ^25 F0/F1 58/64 45/66 46/69 62 F4/F5",
    "KDRM": "45/66 46/69 2E/2B 2F/2C ^3F ^40 ^24 ^26 31 ^25 ^27 4C 58/64 4E 48 5E 5F 63 61",
    "KLRM": "46/69 45/66 58/64 59/65 2E/2B 2F/2C ^24 ^26 31 ^25 ^27 4C 30/2D 4E 48 5E 5F 63 61",
    "KSRM": "45/66 46/69 58/64 ^24 ^3F ^26 ^25 ^40 ^27 2E/2B 3C 2F/2C 4C 5F 31 4E 48 5F 63 61",
    "KTRM": "^24 ^26 ^25 ^27",
    "KURM": "58/64 59/65 46/69 45/66 ^29 ^2A ^24 3C ^26 ^25 31 ^27",
    "KZRM": "^58 ^45 ^2E+2B ^2F+2C ^30+2D ^24 ^25 ^31 ^26 ^27 4C 3C 4E 48 5E 5F 63 61",
    "L2RM": "^58 ^45 ^24 ^29 ^25 ^31 ^26 ^27",
    "LARM": "^24 ^26 31 ^27 ^25 48 2F/2C 5E 45/66 4E 59/65",
    "YLRM": "^24 ^25 ^26 ^27 4C 4E 47 31",
}
CHANGES: Final[Mapping[str, str]] = {
    "6CRM": "1:^24 2:^25 3:^26 4:^27 5:^29",
    "6DRM": "1:^24 2:^25 3:^26 4:^27 5:^29",
    "6ERM": "1:^24 2:^25 3:^26 4:^27",
    "6FRM": "1:^24 2:^25 3:^26 4:^27",
    "A2RM": "12:4C=32 15:4E=33 18:39/47",
    "A3RM": "10:2E/2B=42/43 11:2F/2C=44/45 15:3C 17:48=47",
    "A6RM": "1:^24 2:^25 3:^26 4:^27 5:31 6:45/66",
    "A9RN": "20:5E",
    "AARM": "13:38 15:47 -16",
    "AERM": "13:^92",
    "AHRM": "12:5E",
    "AIRN": "21:6F",
    "ALRM": "13:^92",
    "APRM": "6:^31 23:48",
    "AYRM": "17:5E",
    "B4RM": "17:^5F",
    "BDRM": "17:5E",
    "BJRM": "8:58/64 9:45/66 10:59/65",
    "BKRM": "-5 -8",
    "BORM": "17:5F",
    "C2RM": "5:^31 29:48",
    "C9RM": "6:^31 25:48",
    "CARM": "9:^72",
    "CPRM": "16:47",
    "D1RM": "16:5F 17:63 18:61",
    "D9RM": "16:5F 17:63 18:61 19:8B",
    "DERM": "20:5F",
    "DTRM": "-10",
    "DVRM": "15:3C",
    "E1RM": "19:5F",
    "E3RM": "1:^2E+2B 3:^2F+2C 4:^30+2D 6:^B2+B3",
    "E9RM": "20:5E",
    "EQRM": "12:CB",
    "ETRM": "17:5F",
    "F4RM": "4:D4",
    "F6RM": "-7",
    "FERM": "15:5F",
    "FIRM": "1:F2/F3 3:F6/F7 17:5F",
    "FRRM": "1:F6/F7 3:-/84 11:F2/F3 17:5F",
    "FZRM": "3:46/69",
    "G5RM": "12:F0",
    "G6RM": "12:F0",
    "GGRM": "19:5E",
    "GKRM": "8:3C/75",
    "GTRM": "20:5E",
    "GVRM": "2:^37 3:^42 4:^31 5:^35 6:^43 7:^44 8:^32 9:^38 10:^45 13:^46 16:^47 17:^33 18:^34 19:^36",
    "GXRM": "-2",
    "HCRM": "11:2E",
    "HLRM": "21:5E -17",
    "HWRM": "18:3C/75",
    "I1RM": "23:75",
    "I6RM": "-3",
    "IDRM": "3:45/66",
    "IERM": "1:45/66",
    "IHRM": "1:45/66",
    "IORM": "11:5E",
    "IRRM": "19:5E",
    "JERM": "1:2E+2B 2:2F+2C 3:30+2D 12:46+69 14:45+66",
    "JMRM": "-22",
    "JRRM": "12:5F",
    "KGRM": "17:3C/75",
    "KHRM": "9:^2A",
    "LMRM": "1:23 2:47",
    "LQRM": "6:30/2D",
    "LZRM": "20:5E",
    "M7RM": "7:3C/75 11:47",
    "M9RM": "-5",
    "MARM": "7:3C/75 11:47",
    "MMRM": "17:3C=46",
    "O0RM": "3:03 18:48/47 22:63",
    "O2RM": "2:5A",
    "O8RM": "16:5F",
    "OARM": "17:^5F",
    "OPRM": "17:^5F",
    "OTRM": "18:48/47",
    "OWRM": "1:^24 3:^26 4:^25 6:^27",
    "P4RM": "17:^5F",
    "R2RM": "24:63=4E",
    "R6RM": "11:^34 13:^36 14:^35 16:^37 17:^32 19:^33 20:^38 21:^39 22:^3A",
    "T1RM": "1:2E+2B 3:2F+2C 18:^3C",
    "T4RM": "1:^24 2:^25 3:^26 4:^27 5:^29 6:^2A 8:45/66",
    "T5RM": "14:5E",
    "T9RM": "17:47",
    "TARM": "17:^5F",
    "U0RM": "-13",
    "U3RM": "5:^41 8:^42",
    "U6RM": "12:3C",
    "UBRM": "18:61",
    "UERM": "13:^31",
    "UGRM": "12:^31 14:^4C 15:^3C 16:^4E 17:^5F 19:^48 20:^5F 22:^61",
    "UJRM": "1:^3C 3:^31 14:^4C 15:^5F 16:^4E 17:^4D 18:^61 19:^4F",
    "ULRM": "17:47",
    "UORM": "3:45/66",
    "UPRM": "3:45/66",
    "UQRM": "-8",
    "V2RM": "17:^5F",
    "V3RM": "1:^38 2:^39 3:^34 4:^37 5:^36 6:^41 7:^2E",
    "VVRM": "14:62 -13",
    "VYRM": "8:^2A",
    "W0RM": "8:^2A",
    "W2RM": "8:^2A",
    "WBRM": "17:11",
    "WERM": "14:4C 16:48/47 -19",
    "WQRM": "4:58/64 5:2F/2C",
    "WSRM": "17:^5F",
    "XHRM": "19:5F",
    "XPRM": "16:47",
    "XZRM": "17:5F",
    "Y1RM": "9:29",
    "Y6RM": "25:5F 26:63 27:61 -23",
    "Y7RM": "4:3C",
    "YERM": "20:5E",
    "YGRM": "23:48",
    "YIRM": "21:47",
    "YJRM": "8:^2A 17:^5F",
    "YMRM": "14:48 -18 -19 -20",
    "YORM": "5:59/65 21:47",
    "YPRM": "15:48 21:-/2D",
    "YRRM": "5:59 6:58",
    "YSRM": "11:B2/B3=4232/4233",
    "YTRM": "11:B2/B3=4232/4233",
    "YURM": "11:B2/B3=4232/4233",
    "YVRM": "11:B2/B3=4232/4233",
    "YWRM": "15:31",
    "YXRM": "5:45 6:59",
    "Z2RM": "17:5F",
    "Z6RM": "14:5F",
    "ZDRM": "15:31",
    "ZORM": "2:-/96 5:-/97",
    "ZSRM": "16:47",
    "ZTRM": "12:47",
    "ZURM": "16:47",
}
NAMES: Final[Mapping[str, str]] = {
    "Anti-snore": "UZRM.12",
    "Back down": "BERM.10 T1RM.9",
    "Back exercise": "DNRM.7",
    "Back massage intensity up": "A0RN.14 LYRM.14",
    "Back up": "BERM.7 T1RM.7",
    "Backrest down": "APRN.3",
    "Backrest down and footrest up": "APRN.6",
    "Backrest up": "APRN.1",
    "Chair upright": "APRN.8 OVRM.1",
    "Comfort sleep": "LARM.7",
    "Deep sleep": "AJRN.15 AURN.14",
    "Factory reset": "O0RM.3",
    "Fan timer 2 hours": "D1RM.16 D9RM.16",
    "Fan timer 3 hours": "D1RM.17 D9RM.17",
    "Fan timer 5 hours": "D1RM.18 D9RM.18",
    "Fan timer off": "D9RM.19",
    "Flat": "W7RM.7",
    "Foot down": "EZRM.4 GMRM.4 GVRM.18 KYRM.9 OWRM.6 V3RM.6",
    "Foot massage intensity up": "VURM.16",
    "Foot massage on/off": "B1RM.3 GVRM.19 ONRM.14 THRM.14",
    "Foot up": "EZRM.2 GMRM.3 GVRM.17 KYRM.7 OWRM.3 V3RM.5",
    "Footrest down": "APRN.5",
    "Footrest up": "APRN.4",
    "Head and foot down": "GMRM.6 V3RM.2",
    "Head and foot up": "GMRM.5 V3RM.1",
    "Head down": "0000.2 GMRM.2 V3RM.4",
    "Head massage intensity up": "VURM.14 VVRM.11",
    "Head massage on/off": "ONRM.12 THRM.12",
    "Head up": "0000.1 GMRM.1 V3RM.3",
    "Headrest up": "KSRM.5",
    "Lock": "FRRM.3",
    "Lounge": "FZRM.3 O2RM.2",
    "Lower leg down": "JFRM.18 T1RM.15",
    "Lower leg up": "JFRM.15 T1RM.13",
    "Lumbar 1 down": "A5RN.5",
    "Lumbar 1 up": "A5RN.2",
    "Lumbar 2 down": "A5RN.6 CFRM.6",
    "Lumbar 2 up": "A5RN.3 CFRM.3",
    "Lumbar down": (
        "A6RN.15 ABRM.4 ABRN.19 ACRM.5 ADRM.5 AERM.14 AGRM.20 ALRM.14 ANRM.20 BIRM.9 CFRM.4 "
        "DPRM.8 GLRM.4 J8RM.4 JPRM.15 KDRM.6 KSRM.8 LDRM.9 LGRM.9 LVRM.18 UGRM.8 V2RM.8 XCRM.6 "
        "XLRM.6"
    ),
    "Lumbar up": (
        "A6RN.12 ABRM.3 ABRN.16 ACRM.2 ADRM.2 AERM.12 AGRM.18 ALRM.12 ANRM.18 BIRM.7 CFRM.1 "
        "DPRM.5 GLRM.1 J8RM.3 JPRM.13 KDRM.5 LDRM.7 LGRM.7 LVRM.15 UGRM.5 V2RM.5 XCRM.4 XLRM.4"
    ),
    "Massage intensity 3": "R2RM.24",
    "Massage intensity down": "GVRM.9",
    "Massage intensity up": "GVRM.2",
    "Massage off": "AHRM.12 DFRM.17 Z6RM.14",
    "Massage on/off": "IRRM.19 M7RM.11 MARM.11 T3RM.12 YYRM.16",
    "Massage timer 30 minutes": "O0RM.22",
    "Massage timer or off": (
        "A0RN.17 A2RN.17 A5RN.21 A6RN.18 A9RN.20 ABRN.18 BERM.17 BZRM.14 CFRM.19 DERM.20 DIRM.23 "
        "GLRM.18 KLRM.16 KSRM.14 KZRM.15 LDRM.20 LVRM.17 LYRM.17 LZRM.20 M3RM.17 MRRM.17 R5RM.17 "
        "U1RM.14 U2RM.14 W2RM.17"
    ),
    "Massage timer or on": "MMRM.16 U3RM.17 V2RM.17 WSRM.17",
    "Memory": "WQRM.4",
    "Motor 4 down": "U3RM.8",
    "Motor 4 up": "U3RM.5",
    "Movie": "A4RN.6 K3RM.7 KDRM.13 UZRM.10",
    "Nursing": "K3RM.11 UZRM.11",
    "Pillow back": "LZRM.8 M3RM.8 UERM.8 ZR50.16",
    "Pillow down": (
        "A2RN.14 A5RN.15 ABRN.14 AIRN.14 BERM.12 CFRM.5 FQRM.9 J8RM.6 LDRM.6 LGRM.6 LVRM.13 "
        "T1RM.6 VTRM.8"
    ),
    "Pillow forward": "LZRM.5 M3RM.5 UERM.5 ZR50.13",
    "Pillow up": (
        "A2RN.11 A5RN.12 ABRN.11 AIRN.11 BERM.9 CFRM.2 FQRM.7 J8RM.5 LDRM.4 LGRM.4 LVRM.10 T1RM.4 "
        "VTRM.5"
    ),
    "Position 2": "OMRM.3",
    "Position 3": "OMRM.2",
    "Pressure relief": "AURN.9",
    "Program": "ONRM.9",
    "Reading": "FIRM.1",
    "Recline": "FIRM.3",
    "Recline chair": "OVRM.2",
    "Relax": "AURN.12 FRRM.1",
    "Right head down": "C6RM.3 C7RM.9 ZNRM.10 ZPRM.6 ZRRM.10",
    "Right head up": "C6RM.1 C7RM.7 ZNRM.8 ZPRM.3 ZRRM.8",
    "Roll left side down": "CJRM.5 CKRM.10 ORRM.3 P6RM.5 VZRM.8 WHRM.8 WTRM.10",
    "Roll left side up": "CJRM.2 CKRM.7 ORRM.1 P6RM.2 VZRM.5 WHRM.5 WTRM.7",
    "Roll right side down": "CJRM.11 CKRM.12 ORRM.12 P6RM.11 VZRM.14 WHRM.14 WTRM.12",
    "Roll right side up": "CJRM.8 CKRM.9 ORRM.10 P6RM.8 VZRM.11 WHRM.11 WTRM.9",
    "Save lumbar memory": "AERM.13 ALRM.13",
    "Save position P": "HCRM.5 OMRM.5",
    "Sleep": "UZRM.3",
    "Sleep aid": "AURN.6",
    "Sofa": "WQRM.6",
    "Stop": "YLRM.7",
    "TV": "X6RM.10",
    "Thigh down": "T1RM.12",
    "Thigh up": "T1RM.10",
    "Tilt down": "VDRM.8 ZRI0.8",
    "Tilt foot end down": "LYRM.12",
    "Tilt foot end up": "LYRM.10 VRRM.10",
    "Tilt head end down": "LYRM.3 LZRM.12",
    "Tilt head end up": "LYRM.1 LZRM.10",
    "Tilt up": "VDRM.5 ZRI0.5",
    "Wave massage": "OTRM.18",
    "Whole bed down": "A0RN.8 LYRM.8",
    "Whole bed up": "A0RN.5 LYRM.5",
    "Yoga": "A4RN.11",
    "Zero gravity": "BFRM.6",
}
NO_ALARM: Final = (
    "ABRM ACRM ADRM AERM AFRM AGRM AHRM AIRM AJRM ALRM AMRM ANRM AURN AYRM B4RM B5RM B9RM BDRM BJRM "
    "BRRM BURM BWRM C0RM CBRM D7RM DARM DPRM ERRM F8RM HRRM IQRM O0RM OARM OYRM P4RM T9RM WWRM X7RM "
    "XARM XCRM XFRM XGRM XHRM XLRM XPRM XVRM Y1RM Y7RM Y8RM YGRM YMRM YQRM YRRM YSRM YTRM YURM YVRM "
    "YXRM YYRM Z2RM ZHRM ZIRM JTRM JURM LERM"
)
ALARMS: Final[Mapping[str, str]] = {
    "AJRN": "45 46 58 59 F4",
    "CWRM": "45 46",
    "D3RM": "45 46 58 2E",
    "DFRM": "45 46 58 2E 30 4C 4E",
    "DGRM": "45 46 30",
    "FARM": "45 46 2E 2F 4C 4E",
    "FERM": "45 46 2E 2F",
    "FFRM": "45 6B 46 58 59 2E 2F",
    "FHRM": "45 46 58 59 2E",
    "K6RM": "45 46 58 2E 4C 4E",
    "K8RM": "45 46 2E",
    "K9RM": "45 46 2E",
    "KKRM": "45 2E 4C 4E",
    "KSRM": "2E 2F",
    "LGRM": "46 2E 4C 4E",
    "O9RM": "45 58 59 2E 2F 4C 4E",
    "WLRM": "45 46 58 59 2E 2F",
    "WNRM": "45 46 58 2E 2F",
    "YIRM": "45 46 2E",
    "YORM": "45 46 2E",
}

# Remotes with tabs that the shared catalogs lack, and what each tab sends in the frame.
TABS: Final[Mapping[str, tuple[int, ...]]] = {"KTRM": (0, 1, 2), "KURM": (0, 1)}

# The remotes that send one bare byte to a characteristic other than the two framed ones.
# The app frames the keys of all others everywhere. Up to Brentwood Base's remotes most are
# of the first kind, later ones of the second.
FRAMED_EARLY: Final = (
    "A9RM BBRM BCRM BDRM BLRM I3RM I6RM IIRM IJRM IRRM O0RM OSRM OTRM OURM OVRM OWRM P6RM URRM UVRM "
    "UWRM UYRM V4RM VIRM VSRM WBRM WCRM WDRM WERM WJRM WKRM WMRM WTRM XARM XGRM XIRM XORM XQRM Y0RM "
    "Y1RM Y2RM Y8RM YERM YXRM ZRA2"
)
ONE_BYTE_LATE: Final = (
    "200I 200U 400I 800I B6RU BRRM DDRM DVRM FC20 HERM KERM KNRM KSRM LJRM XXRM XYRM YLRM Z0RM Z2RM Z3RM Z4RM Z5RM Z7RM Z8RM Z9RM "
    "ZARM ZBRM ZCRM ZERM ZFRM ZGRM ZHRM ZIRM ZJRM ZLRM ZMRM ZORM ZPRM"
)

# Keys whose one-byte form is another key's code, or stops the app: 30 minutes saves memory 1
# on ILRM, a save raises the whole bed on U3RM, 20 minutes is 30 on A3RM. GVRM's head keys
# send its foot codes there.
FRAMED_ONLY: Final[Mapping[str, frozenset[int]]] = {
    "A3RM": frozenset({0x63}),
    "BGRM": frozenset({0xA1, 0xA2, 0xA3, 0xA4, 0xA5}),
    "GVRM": frozenset({0x31, 0x32, 0x35}),
    "ILRM": frozenset({0x90}),
    "U3RM": frozenset({0x6A}),
}
# Remotes with a table of their own on every connection, as the usual code and the one sent.
OWN_CODES: Final[Mapping[str, Mapping[int, int]]] = {
    "0000": {0x24: 0xDC, 0x25: 0xDD},
    "GVRM": {},
    "V3RM": {0x24: 0x34, 0x25: 0x37, 0x26: 0x36, 0x27: 0x41, 0x29: 0x38, 0x2A: 0x39, 0x2E: 0x2E},
}
# Keys the app repeats while held on a one-byte connection, though it sends the framed ones once.
ONE_BYTE_HELD: Final[Mapping[str, str]] = {
    "A3RM": "1 2 3 17",
    "BERM": "2 5 8 11 15 16 17 18 19 20 21 22 24",
    "MMRM": "1 2 3 4 11 12 13 14 16 17 18 19 21 22 24",
    "ONRM": "1 2 3 4 6 9 12 13 14 15 16 17 18 19 20 21",
    "R2RM": "1 2 3 4 11 12 13 14 16 17 18 19 20 21",
    "THRM": "1 2 3 4 12 13 14 15 16 17 18 19 20 21",
    "TZRM": "8",
}
# A byte sent once before every key on a one-byte connection.
ONE_BYTE_WAKE: Final[Mapping[str, int]] = {"BERM": 0x6D}

# Bluetooth name prefixes that open another remote.
ALIASES: Final[Mapping[str, str]] = {
    "MPE_HJ001": "ZRA2",
    "MPE_HJ002": "TWRM",
    "MPE_HJ003": "WPRM",
    "MPE_HJ005": "WPRM",
    "MPE_HJ006": "BNRM",
    "MPE_HJ008": "BLRM",
    "MPE_HJ010": "ZRA2",
    "MPE_HJ011": "ZRA2",
    "MPE_HJ012": "ZRA2",
}
# Names the app lists and then asks for the code, or shows a menu of remotes.
ASKS: Final = ("QRRM", "COOL", "209A", "ZRS0", "ZRS1", "ZRS2", "ZRS3")
# Listed too, but said of too many devices to suggest the app for them.
VAGUE_NAMES: Final = ("0000", "COOL", "209A")
