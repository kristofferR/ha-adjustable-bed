"""Richmat's remote apps under other brands.

SleepMor, 朗乐福 (Longlife) and Position Beds are the same remote with their own
list of product codes. The products, their buttons and key codes are in
``richmat_remote_catalog.py``. Nisco Base, Velocity Sleep and 普托米亚 sell their
products by name, so ``richmat_brand_catalog.py`` lists them. Another app of
this family is one more ``APPS`` row.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from functools import cache
from typing import Any, Final

from ..const import (
    BED_TYPE_LONGLIFE,
    BED_TYPE_NISCO_BASE,
    BED_TYPE_PERDORMIRE,
    BED_TYPE_POSITION_BEDS,
    BED_TYPE_SLEEPMOR,
    BED_TYPE_VELOCITY_SLEEP,
    CONF_BED_TYPE,
    CONF_PROTOCOL_VARIANT,
)
from ..execution import STREAM_HOLD
from .richmat import RichmatProfile
from .richmat_brand_catalog import NISCO, PERDORMIRE, VELOCITY, Pages, Product
from .richmat_remote_catalog import ALARM_CODES, CONTROLS, REMOTES, Control, Remote


@dataclass(frozen=True, slots=True)
class App:
    """One brand of the app and where its product list differs from the shared table."""

    key: str
    name: str
    package: str
    version: str
    version_code: int
    wire: RichmatProfile
    # Products of the shared table this app does not know.
    without: frozenset[str] = frozenset()
    # Products this app shows without their alarm page.
    without_alarms: frozenset[str] = frozenset()
    # The only products of the shared table this build accepts.
    only: frozenset[str] = frozenset()
    # Products of an app that does not use the shared table, by the name it sells.
    own: Mapping[str, Product] | None = None
    # What the app looks for in a Bluetooth name, when not every brand's words.
    keywords: tuple[str, ...] = ()
    # Products for which this app shows the handset, box and C8 pairing diagram.
    hardware_pairing: frozenset[str] = frozenset()


# The two newer code bases look for fewer names.
_BRAND_KEYWORDS: Final = ("QRRM", "COOL", "MPE_", "209A", "BED-")


def _wire(key: str) -> RichmatProfile:
    return RichmatProfile(
        key=key,
        transports=("n1", "w1", "w2", "w3", "w4", "w5"),
        execution=STREAM_HOLD,
        motor_repeat_ms=100,
    )


APPS: Final[Mapping[str, App]] = {
    app.key: app
    for app in (
        App(
            BED_TYPE_SLEEPMOR,
            "SleepMor",
            "com.richmat.SleepMor",
            "1.0.3",
            10300,
            _wire(BED_TYPE_SLEEPMOR),
            without=frozenset({
                "PSRN", "TDRN", "TWRN", "TXRN", "U2RN", "U3RN", "U6RN", "UCRN", "UDRN", "UNRN",
                "URRN", "USRN", "UTRN", "UXRN", "VARN", "W3RN", "W8RN",
            }),
            without_alarms=frozenset({"CORN", "CPRN"}),
            hardware_pairing=frozenset({"UARM"}),
        ),
        App(
            BED_TYPE_LONGLIFE, "朗乐福智能床 (Longlife)", "com.richmat.longlife", "2.0.5", 20500,
            _wire(BED_TYPE_LONGLIFE),
            hardware_pairing=frozenset({"UARM", "MLRM"}),
        ),
        App(
            BED_TYPE_POSITION_BEDS, "Position Beds", "com.richmat.positionbeds", "1.0.0", 10001,
            _wire(BED_TYPE_POSITION_BEDS),
            only=frozenset({"IPRM", "IQRM"}),
            keywords=(
                "QRRM", "MlRM", "COOL", "Cool", "MPE_", "209A05", "208A14", "200U", "FC200",
                "200I", "400I", "800I", "L&P-", "L&P ", "BED-",
            ),
        ),
        App(
            BED_TYPE_NISCO_BASE, "Nisco Base", "com.richmat.niscobase", "1.1.2", 11204,
            _wire(BED_TYPE_NISCO_BASE),
            own=NISCO, keywords=_BRAND_KEYWORDS,
        ),
        App(
            BED_TYPE_VELOCITY_SLEEP, "Velocity Sleep", "com.richmat.velocity", "1.0.1", 10100,
            _wire(BED_TYPE_VELOCITY_SLEEP),
            own=VELOCITY, keywords=_BRAND_KEYWORDS,
        ),
        App(
            BED_TYPE_PERDORMIRE, "普托米亚 (Perdormire)", "com.richmat.perdormire", "1.0.2", 10200,
            _wire(BED_TYPE_PERDORMIRE),
            own=PERDORMIRE, keywords=_BRAND_KEYWORDS,
        ),
    )
}

# Names that show a picture list instead of a remote, and what each picture picks.
PICKERS: Final[Mapping[str, Mapping[str, str]]] = {
    "ZRS0": dict.fromkeys(("B8TT", "B9TT"), ""),
    "ZRS1": dict.fromkeys(("ZRI0", "I4RM", "I5RM", "D7RM"), ""),
    "ZRS2": dict.fromkeys(("ZR00", "ZR01"), ""),
    "ZRS3": dict.fromkeys(("APRM", "AQRM"), ""),
    "ZRS4": dict.fromkeys(("MDRM", "MERM", "MFRM", "MGRM"), ""),
    "ZRS5": dict.fromkeys(("J6RM", "MCRM", "CORN"), ""),
    "ZRS6": dict.fromkeys(("CPRN", "CORN"), ""),
    "MZRN": dict.fromkeys(("PGRN", "PHRN"), ""),
    "NTRN": dict.fromkeys(("FFRN", "NURN"), ""),
    "MHRN": {
        "HQRN": "H158B with massage",
        "HNRN": "H158B without massage",
        "MJRN": "H109 with massage",
        "M7RN": "H109 without massage",
    },
}
# V9RM and RNRN ask which base; the second one has its own layout.
SPLIT: Final = "/split"
# These show their alarm page without waiting for the bed's clock reply.
ALARM_WITHOUT_REPLY: Final = frozenset(
    {"PNRN", "BCRM", "O0RM", "OTRM", "P1RM", "ICARE_MASSAGE", "ICARE_MASSAGE_BELT"}
)
# Its alarms can also set position, vibration, light and sound one by one.
SPECIAL_ALARM: Final = "QKRN"
SPECIAL_ALARM_CODE: Final = 0xFF
# The one product whose alarm mode 1 has its own key.
_ALARM_CODES_BY_PRODUCT: Final[Mapping[str, Mapping[str, int]]] = {"ESRN": {"wake_mode_1": 0xF5}}
# Bluetooth recliners, chairs and one basketball stand on the same modules.
SEATS: Final = frozenset({"APRN", "BBRM", "GXRN", "J2RN", "LNRM", "OVRM", "R5RN", "W8RM"})
STANDS: Final = frozenset({"BSRM", "E2RM"})
# Light on-times each light page offers, in seconds. Zero keeps it on.
LIGHT_SECONDS: Final[Mapping[str, tuple[int, ...]]] = {
    "wheel": tuple(range(0, 901, 60)),
    "timer": tuple(range(0, 901, 60)),
    "eight": (0, 300, 600, 900),
    "long": (0, 1800, 3600, 14400, 28800),
    "steps": (
        300, 450, 600, 750, 900, 1080, 1260, 1440, 1620, 1800, 7200, 12600, 18000, 23400, 28800,
    ),
    # The light strip takes whole minutes.
    "strip": tuple(
        60 * minutes
        for minutes in (5, 8, 10, 13, 15, 18, 21, 24, 27, 30, 120, 210, 300, 390, 480)
    ),
}
_NO_PAGES: Final = Pages()


@cache
def _table() -> Mapping[str, Remote]:
    return {code: remote for remote in REMOTES for code in remote.codes.split()}


@cache
def products(app: str) -> Mapping[str, Remote]:
    """The app's remotes by product code."""
    selected = APPS[app]
    if selected.own is not None:
        return {code: product.remote for code, product in selected.own.items()}
    return {
        code: remote._replace(alarms="", repeat_alarm=False)
        if code in selected.without_alarms
        else remote
        for code, remote in sorted(_table().items())
        if code not in selected.without and (not selected.only or code in selected.only)
    }


def pages(app: str, code: str) -> Pages:
    """What this product has beyond its buttons, light and alarms."""
    own = APPS[app].own
    return own[code].pages if own is not None and code in own else _NO_PAGES


def controls(remote: Remote) -> dict[str, Control]:
    """The remote's buttons by item."""
    listed = (key if isinstance(key, Control) else CONTROLS[key] for key in remote.controls)
    return {control.item: control for control in listed}


def reset_code(code: str) -> int | None:
    """The key this remote draws as "Factory Reset", whichever Richmat app shows the remote."""
    remote = _table().get(code)
    reset = controls(remote).get("FactoryReset") if remote is not None else None
    return reset.code if reset is not None else None


def alarm_codes(code: str, remote: Remote) -> dict[str, int]:
    """The key each wake action of this product stores in an alarm."""
    own = _ALARM_CODES_BY_PRODUCT.get(code, {})
    return {action: own.get(action, ALARM_CODES[action]) for action in remote.alarms.split()}


def _label(code: str) -> str:
    base, split, _ = code.partition(SPLIT)
    if split:
        return f"{base}, split head base"
    if f"{code}{SPLIT}" in _table():
        return f"{code}, standard base"
    shown = [
        f"{picker} {picture}".strip() for picker, targets in PICKERS.items()
        if (picture := targets.get(code)) is not None
    ]
    return f"{code} ({' or '.join(shown)})" if shown else code


@cache
def choices(app: str) -> dict[str, str]:
    """Setup's product choices with the label the user searches."""
    if (own := APPS[app].own) is not None:
        return {code: product.label for code, product in own.items()}
    return {code: _label(code) for code in products(app)}


def needs_hardware_pairing(data: Mapping[str, Any]) -> bool:
    """Whether this setup's bed answers its app only after a pairing step on the hardware."""
    app = APPS.get(data.get(CONF_BED_TYPE, ""))
    return app is not None and data.get(CONF_PROTOCOL_VARIANT) in app.hardware_pairing
