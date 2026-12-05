"""Ordered status dispatch for Sleep Sophie 4.0."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from ...codec.ff_frame import control, query
from ...controller_state import StateUpdate
from ...profiles.ff_frame import SolaceCommands as C
from .controller import preset_selected
from .sophie_state import FOOT_LEVEL, HEAD_LEVEL, WAVE


@dataclass(frozen=True)
class _Rule:
    pattern: bytes
    preset: str | None = None
    saved: bool = True
    exact: bool = False
    context: int | None = None
    next_context: int | None = None
    excluded: tuple[bytes, ...] = ()
    excluded_exact: bytes | None = None


# Some matches change only hidden Android indicators. They still prevent later
# matches and, in some cases, change the context for the next callback.
_RULES: Final = (
    _Rule(b"\x00\xa5", "tv"),
    _Rule(b"\x00\xa9", "zero_g"),
    _Rule(b"\x00\xaa", "memory_1"),
    _Rule(b"\x00\xab", "memory_2"),
    _Rule(b"\x00\xaf", "anti_snore", excluded_exact=C.PROGRAM_MEMORY_1_SELECTED),
    _Rule(control(0x33, arg=0x30), exact=True),
    _Rule(control(0x33, arg=0x3F), exact=True),
    _Rule(control(0x34, arg=0x40), exact=True),
    _Rule(control(0x34, arg=0x4F), exact=True),
    _Rule(C.PROGRAM_MEMORY_1, "memory_1", exact=True),
    _Rule(C.PROGRAM_MEMORY_1_SELECTED, "memory_1", False, exact=True),
    _Rule(C.PROGRAM_MEMORY_2, "memory_2", exact=True),
    _Rule(C.PROGRAM_MEMORY_2_SELECTED, "memory_2", False, exact=True),
    _Rule(C.PROGRAM_TV, "tv", exact=True),
    _Rule(C.PROGRAM_TV_DESELECTED, "tv", False, exact=True),
    _Rule(C.PROGRAM_ZERO_G, "zero_g", exact=True),
    _Rule(C.PROGRAM_ZERO_G_DESELECTED, "zero_g", False, exact=True),
    _Rule(C.PROGRAM_ANTI_SNORE, "anti_snore"),
    _Rule(C.PROGRAM_ANTI_SNORE_DESELECTED, "anti_snore", False, exact=True),
    _Rule(control(0x31, arg=0x10), exact=True),
    _Rule(control(0x31, arg=0x1F), exact=True),
    _Rule(control(0x32, arg=0x20), exact=True),
    _Rule(control(0x32, arg=0x2F), exact=True),
    _Rule(query(0x24, 3), "memory_1", False, next_context=1),
    _Rule(b"\x00\x0a", "memory_1", context=1),
    _Rule(query(0x28, 9), "memory_1", False, next_context=1),
    _Rule(query(0x28, 3), "memory_1", False, next_context=1),
    _Rule(query(0x76, 9), next_context=1),
    _Rule(b"\x00\x33", context=1),
    _Rule(query(0x64, 9), next_context=1),
    _Rule(b"\x00\x31", context=1, excluded=(b"\x16\xd4",)),
    # The app's two register 1F matchers use the trailers from register 28.
    _Rule(bytes.fromhex("ffffffff03001f00091f0e"), "memory_1", False, next_context=12),
    _Rule(b"\x00\x0a", "memory_1", context=12),
    _Rule(bytes.fromhex("ffffffff03001f00039f09"), "memory_1", False, next_context=12),
    _Rule(query(0x30, 3), "memory_2", False, next_context=3),
    _Rule(b"\x00\x0b", "memory_2", context=3),
    _Rule(query(0x31, 9), "memory_2", False, next_context=3),
    _Rule(query(0x2C, 3), "memory_2", False, next_context=3),
    _Rule(query(0x7F, 9), next_context=3),
    _Rule(b"\x00\x34", context=3),
    _Rule(query(0x6D, 9), next_context=3),
    _Rule(b"\x00\x32", context=3, excluded=(b"\x56\xd5",)),
    _Rule(query(0x14, 3), "tv", False, next_context=5),
    _Rule(b"\x00\x05", "tv", context=5),
    _Rule(query(0x16, 9), "tv", False, next_context=5),
    _Rule(query(0x18, 3), "tv", False, next_context=5),
    _Rule(b"\x00\x31", context=5, excluded=(query(0x31, 9),)),
    _Rule(b"\x00\x33", context=5),
    _Rule(query(0x1C, 3), "zero_g", False, next_context=7),
    _Rule(b"\x00\x09", "zero_g", context=7, excluded=(
        b"\xbf\x0b", b"\xae\xc0", b"\x7e\xc2", b"\x1f\x0e", b"\xce\xc9",
    )),
    _Rule(query(0x1F, 9), "zero_g", False, next_context=7),
    _Rule(query(0x20, 3), "zero_g", False, next_context=7),
    _Rule(b"\x00\x32", context=7, excluded=(b"\x56\xd5",)),
    _Rule(b"\x00\x34", context=7),
    _Rule(query(0x3A, 9), "anti_snore", False, next_context=13),
    _Rule(b"\x00\x0f", "anti_snore", context=13),
    _Rule(query(0x38, 3), "anti_snore", False, next_context=9),
    _Rule(b"\x00\x0f", "anti_snore", context=9),
)


class SavedPositionFeedback:
    """Interpret the first matching callback rule with this link's context."""

    def __init__(self) -> None:
        self._context = 0

    def consume(self, frame: bytes) -> list[StateUpdate]:
        for rule in _RULES:
            if rule.context is not None and self._context != rule.context:
                continue
            if not (frame == rule.pattern if rule.exact else rule.pattern in frame):
                continue
            if frame == rule.excluded_exact or any(excluded in frame for excluded in rule.excluded):
                continue
            if rule.next_context is not None:
                self._context = rule.next_context
            return [preset_selected(rule.preset)(rule.saved)] if rule.preset else []
        self._context = 10
        return []


_MASSAGE: Final = (
    (b"\x01\x00", HEAD_LEVEL(0)),
    (b"\x01\x1e", HEAD_LEVEL(1)),
    (b"\x01\x1f", HEAD_LEVEL(2)),
    (b"\x01\x20", HEAD_LEVEL(3)),
    (b"\x02\x00", FOOT_LEVEL(0)),
    (b"\x02\x21", FOOT_LEVEL(1)),
    (b"\x02\x22", FOOT_LEVEL(2)),
    (b"\x02\x23", FOOT_LEVEL(3)),
    (b"\x03\x24", WAVE(1)),
    (b"\x03\x25", WAVE(2)),
    (b"\x03\x26", WAVE(3)),
    (b"\x03\x27", WAVE(4)),
)


def massage_feedback(data: bytes) -> list[StateUpdate]:
    for pattern, update in _MASSAGE:
        if pattern in data:
            return [update]
    return [HEAD_LEVEL(0), FOOT_LEVEL(0), WAVE(0)] if b"\x00\x1c" in data else []


def timer_expired(data: bytes) -> bool:
    return any(
        frame + bytes.fromhex("ffffff0500050000c701") in data
        for frame in (C.LIGHT_TIMER_10_MIN, C.LIGHT_TIMER_8_HOURS, C.LIGHT_TIMER_10_HOURS)
    )
