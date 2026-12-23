"""Richmat's remote app under other brands: SleepMor and 朗乐福 (Longlife).

Every app is the same remote with its own list of product codes. The products,
their buttons and key codes are in ``richmat_remote_catalog.py``. Another app of
this family is one more ``APPS`` row.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from functools import cache
from typing import Any, Final

from ..const import (
    BED_TYPE_LONGLIFE,
    BED_TYPE_SLEEPMOR,
    CONF_BED_TYPE,
    CONF_PROTOCOL_VARIANT,
)
from ..execution import STREAM_HOLD
from .richmat import RichmatProfile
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
        ),
        App(
            BED_TYPE_LONGLIFE, "朗乐福智能床 (Longlife)", "com.richmat.longlife", "2.0.5", 20500,
            _wire(BED_TYPE_LONGLIFE),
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
# The control box, the hand remote and the Bluetooth module are paired once by hand.
HARDWARE_PAIRING: Final = frozenset({"UARM", "MLRM"})
# These show their alarm page without waiting for the bed's clock reply.
ALARM_WITHOUT_REPLY: Final = frozenset({"PNRN", "BCRM", "O0RM", "OTRM", "P1RM"})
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
}


@cache
def _table() -> Mapping[str, Remote]:
    return {code: remote for remote in REMOTES for code in remote.codes.split()}


@cache
def products(app: str) -> Mapping[str, Remote]:
    """The app's remotes by product code."""
    selected = APPS[app]
    return {
        code: remote._replace(alarms="", repeat_alarm=False)
        if code in selected.without_alarms
        else remote
        for code, remote in sorted(_table().items())
        if code not in selected.without
    }


def controls(remote: Remote) -> dict[str, Control]:
    """The remote's buttons by item."""
    return {control.item: control for control in (CONTROLS[index] for index in remote.controls)}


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
    return {code: _label(code) for code in products(app)}


def needs_hardware_pairing(data: Mapping[str, Any]) -> bool:
    """Whether this setup's bed answers its app only after a pairing step on the hardware."""
    return data.get(CONF_BED_TYPE) in APPS and data.get(CONF_PROTOCOL_VARIANT) in HARDWARE_PAIRING
