"""W.Silver Products 1.1.23 bindings verified on the shared Richmat protocol."""

from typing import Final

# These two-character surfaces are saved selectors, not advertised name prefixes.
SHORT_MODELS: Final = frozenset({"2i", "3i", "4i"})
USB_MODELS: Final = frozenset({"d1rn", "e2rn", "enrn"})
USB_CODE: Final = 0xC4
KEEP_MS: Final = 80
ONCE_END_S: Final = 0.1

# (Group, user-facing name, opcode). These layouts take the same key path as
# the preceding W.Silver builds, but some opcodes have a different meaning.
SPECIAL_TAPS: Final = {
    "durn": (("SWING_TOGGLE", "Toggle swing", 0xD8), ("SWING_SLEEP", "Swing sleep", 0x76)),
    "dlrn": (("SWING_TOGGLE", "Toggle swing", 0xD8), ("SWING_MODE", "Cycle swing mode", 0xD6)),
    "djrn": (("TIMING_LEVEL", "Timing levelling", 0xFE),),
    "dkrn": (("TIMING_LEVEL", "Timing levelling", 0xFE),),
}
