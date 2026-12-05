"""AxisDrive Bed Control 3.3.6 layouts over Classic Richmat."""

from collections.abc import Mapping
from typing import Final

from ..const import BED_TYPE_RICHMAT_CLASSIC_APPS, CONF_BED_TYPE, CONF_PROTOCOL_VARIANT

APP: Final = "axisdrive"
NAME: Final = "AxisDrive Bed Control"
LAYOUTS: Final = (
    "6BRM", "A3RM", "B6RM", "D1RM", "U3RM", "WLRM", "Y4RM", "Y6RM", "YFRM", "YGRM", "6CRM", "6DRM",
    "6ERM", "6FRM", "A0RM", "A1RM", "A2RM", "A6RM", "A7RM", "A8RM", "A9RM", "AARM", "ABRM", "ACRM",
    "ADRM", "AERM", "AFRM", "AGRM", "AHRM", "AIRM", "AJRM", "AKRM", "B0RM", "B1RM", "B2RM", "B3RM",
    "B4RM", "B5RM", "B7RM", "B8RM", "B8TT", "B9RM", "B9TT", "BARM", "BBRM", "BCRM", "BDRM", "BERM",
    "BFRM", "BGRM", "BHRM", "BIRM", "BJRM", "BKRM", "BLRM", "BMRM", "BNRM", "BPRM", "BZRM", "D0RM",
    "D2RM", "D4RM", "D5RM", "D6RM", "D7RM", "GMRM", "GVRM", "I0RM", "I1RM", "I2RM", "I3RM", "I4RM",
    "I5RM", "I6RM", "I7RM", "I8RM", "I9RM", "IARM", "IBRM", "ICRM", "IDRM", "IERM", "IFRM", "IGRM",
    "IHRM", "IIRM", "IJRM", "IKRM", "ILRM", "IMRM", "INRM", "IORM", "IPRM", "IQRM", "IRRM", "M3RM",
    "M4RM", "M5RM", "M6RM", "M7RM", "M9RM", "MARM", "MLRM", "MMRM", "MRRM", "O0RM", "O1RM", "O2RM",
    "O3RM", "O4RM", "O5RM", "O6RM", "O7RM", "O8RM", "O9RM", "OARM", "OMRM", "ONRM", "OORM", "OPRM",
    "OQRM", "ORRM", "OSRM", "OTRM", "OURM", "OVRM", "OWRM", "OXRM", "OYRM", "OZRM", "P0RM", "P1RM",
    "P2RM", "P3RM", "P4RM", "P5RM", "P6RM", "P9RM", "R2RM", "R5RM", "R6RM", "S9RM", "SARM", "T0RM",
    "T1RM", "T2RM", "T4RM", "T5RM", "T6RM", "T7RM", "T8RM", "T9RM", "TARM", "TBRM", "THRM", "TLRM",
    "TWRM", "TZRM", "U0RM", "U1RM", "U2RM", "U4RM", "U5RM", "U7RM", "U8RM", "U9RM", "UARM", "UBRM",
    "UCRM", "UDRM", "UERM", "UFRM", "UGRM", "UHRM", "UIRM", "UJRM", "UKRM", "ULRM", "UMRM", "UNRM",
    "UORM", "UPRM", "UQRM", "URRM", "UTRM", "UURM", "UVRM", "UWRM", "UXRM", "UYRM", "UZRM", "V0RM",
    "V1RM", "V2RM", "V3RM", "V4RM", "V5RM", "V6RM", "V7RM", "V8RM", "V9RM", "VARM", "VBRM", "VCRM",
    "VDRM", "VERM", "VFRM", "VGRM", "VHRM", "VIRM", "VJRM", "VKRM", "VLRM", "VMRM", "VNRM", "VORM",
    "VPRM", "VQRM", "VRRM", "VSRM", "VTRM", "VURM", "VVRM", "VWRM", "VXRM", "VYRM", "VZRM", "W0RM",
    "W1RM", "W2RM", "W3RM", "W4RM", "W5RM", "W6RM", "W7RM", "W8RM", "W9RM", "WARM", "WBRM", "WCRM",
    "WDRM", "WERM", "WGRM", "WHRM", "WIRM", "WJRM", "WKRM", "WMRM", "WNRM", "WORM", "WPRM", "WQRM",
    "WRRM", "WSRM", "WTRM", "WURM", "WVRM", "WWRM", "WXRM", "WYRM", "WZRM", "X0RM", "X1RM", "X2RM",
    "Y1RM", "Y2RM", "Y3RM", "Y5RM", "Y7RM", "Y8RM", "Y9RM", "YARM", "YBRM", "YCRM", "YDRM", "YERM",
    "YHRM", "YIRM", "YJRM", "YKRM", "YMRM", "YNRM", "YORM", "YPRM", "ZR00", "ZR01", "ZR10", "ZR11",
    "ZR12", "ZR20", "ZR21", "ZR30", "ZR40", "ZR50", "ZR51", "ZR60", "ZR70", "ZR80", "ZRA0", "ZRA1",
    "ZRA2", "ZRI0",
)
MANUAL_ALIASES: Final = {"B6RU": "B6RM"}
LONG_PRESS_TICKS: Final = {"WLRM": 33, "Y4RM": 33}


def is_axisdrive(data: Mapping[str, object]) -> bool:
    return (
        data.get(CONF_BED_TYPE) == BED_TYPE_RICHMAT_CLASSIC_APPS
        and data.get(CONF_PROTOCOL_VARIANT) == APP
    )
