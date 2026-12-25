"""Which key ends a position that a Richmat box runs by itself, per remote and box.

``6E`` only lets a key go: the apps send it after every tap, and the bed still goes all
the way to Flat or Zero G. Another key ends the position. The maker's own is ``47``,
"motor and massage all off", which its apps send for the spoken "stop". It is not that
key everywhere, so a remote gets it only here.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Final

from .richmat_remote_apps import SEATS, STANDS

ALL_OFF: Final = 0x47

# Remotes whose own table rules ``47`` out, on both boxes: it is Flat on K6RN, the next
# massage mode on D7RM, and only ``MassageModeAllOff`` on E9RM, HLRM, I4RM and I5RM.
# HTRM's all-off key is ``5F``, which only times a massage elsewhere. No app has a table
# for PERM.
FLAT_ON_ALL_OFF: Final = frozenset({"K6RN"})
WITHOUT_ALL_OFF: Final = FLAT_ON_ALL_OFF | {
    "D7RM", "E9RM", "HLRM", "HTRM", "I4RM", "I5RM", "PERM",
}
# Remotes with an all-off key of their own: ``MotorAndMassageAllOff`` in RMControl, Good
# Vibe Sleep, GM Control, MLILY or SleepMor, or drawn as STOP. Every app sends ``47`` for it.
ALL_OFF_KEYS: Final = frozenset({
    "A9RN", "APRM", "BHRM", "BIRM", "C9RM", "CPRM", "GTRM", "LMRM", "O4RM", "OURM", "OWRM",
    "P5RM", "V6RM", "YERM", "Z6RM", "ZERM",
})
# Remotes with key codes of their own on the older box, which takes one bare byte. There
# ``47`` is constant massage on ONRM and THRM, and nothing says it is all off on the others.
OWN_ONE_BYTE_CODES: Final = frozenset({
    "6BRM", "6CRM", "6DRM", "6ERM", "6FRM", "A3RM", "A6RM", "ACRN", "BERM", "GMRM", "GVRM",
    "MMRM", "ONRM", "R2RM", "T4RM", "THRM", "TWRM", "TZRM", "V3RM", "VYRM", "W0RM", "W2RM",
    "YJRM",
})

# Seats, stands and desks on the same modules.
NOT_BEDS: Final = SEATS | STANDS | {"FWRM", "WFRM"}

HEAD_UP: Final = 0x24
# Every key that raises a section, Head up first. The next one starts a bed without a head.
_UP: Final = (HEAD_UP, 0x26, 0x29, 0x3F, 0x41, 0x43, 0x5B, 0x56, 0x71, 0x73, 0x7A, 0x96, 0xD0)
_DOWN: Final = (0x25, 0x27, 0x2A, 0x40, 0x42, 0x44, 0x5C, 0x57, 0x72, 0x74, 0x7B, 0x97, 0xD1)
MOTORS: Final = frozenset({*_UP, *_DOWN})
# Every key the bed goes on from by itself: flat, the presets, the memories and the
# programmes that rock the bed or help its owner up.
POSITIONS: Final = frozenset({
    0x21, 0x22, 0x23, 0x2E, 0x2F, 0x30, 0x31, 0x3D, 0x3E, 0x45, 0x46, 0x58, 0x59, 0x5A, 0x6B,
    0x6C, 0x70, 0x76, 0x85, 0x86, 0x87, 0x88, 0x8C, 0x8E, 0x91, 0x93, 0xB2, 0xBA, 0xC5, 0xE5,
    0xF0, 0xF2, 0xF4, 0xF6, 0xFE,
})


@dataclass(frozen=True, slots=True)
class StopKeys:
    """What Stop presses on one remote and box, and the keys it has to follow."""

    all_off: bool
    """Stop sends ``47``, at any time."""
    tap: int | None
    """The motor key Stop taps instead while a position may run."""
    motors: frozenset[int]
    positions: frozenset[int]


# GVRM has keys of its own on the older box, the same in every app.
_GVRM_ONE_BYTE: Final = StopKeys(
    all_off=False, tap=0x31, motors=frozenset({0x31, 0x32, 0x33, 0x34}),
    positions=frozenset({0x42, 0x43, 0x44, 0x45}),
)

# An app whose remotes all use the ordinary keys, and which never sends ``47`` to stop.
PLAIN: Final = StopKeys(all_off=False, tap=HEAD_UP, motors=MOTORS, positions=POSITIONS)


def stop_keys(
    codes: Iterable[int] | Mapping[int, int],
    *,
    sends_all_off: bool,
    remote: str = "",
    one_byte: bool = False,
) -> StopKeys | None:
    """The keys of one remote's table, given as its codes on the newer box.

    A remote with its own codes on the older box gives them as a mapping. ``sends_all_off``
    says that its app sends ``47`` to end a movement, for one of its remotes or as speech.
    """
    sent = codes if isinstance(codes, Mapping) else {code: code for code in codes}
    remote = remote.strip().upper()[:4]  # Some apps give it a suffix.
    if remote in NOT_BEDS:
        return None
    if one_byte and remote == "GVRM" and HEAD_UP not in sent:
        return _GVRM_ONE_BYTE  # A remote chosen without an app sends the ordinary keys here too.
    flat = {ALL_OFF} if remote in FLAT_ON_ALL_OFF else set[int]()
    return StopKeys(
        all_off=(sends_all_off or ALL_OFF in sent and remote in ALL_OFF_KEYS)
        and remote not in WITHOUT_ALL_OFF
        and not (one_byte and remote in OWN_ONE_BYTE_CODES),
        tap=next((sent[code] for code in _UP if code in sent), None),
        motors=frozenset(value for code, value in sent.items() if code in MOTORS),
        positions=frozenset(value for code, value in sent.items() if code in POSITIONS | flat),
    )
