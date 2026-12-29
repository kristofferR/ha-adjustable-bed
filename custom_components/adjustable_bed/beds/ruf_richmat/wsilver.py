"""W.Silver Products 1.1.23 bindings verified on the shared Richmat protocol."""

from typing import Final

# These two-character surfaces are saved selectors, not advertised name prefixes.
SHORT_MODELS: Final = frozenset({"2i", "3i", "4i"})
THREE_SLOT_MODELS: Final = frozenset({"7irm", "amrn"})
SNORE_WITHOUT_REPORT: Final = frozenset({"a5rn", "afrn", "garm"})
USB_MODELS: Final = frozenset({"d1rn", "e2rn", "enrn"})
USB_CODE: Final = 0xC4
MUSIC_LOCK_MODELS: Final = frozenset({"egrn", "f2rn"})
ALARM_MODE: Final = "alarm_mode"
ALARM_MODE_CODE: Final = 0xF5
KEEP_MS: Final = 80
ONCE_END_S: Final = 0.1
MASSAGE_SEND_DELAY_S: Final = 0.1
ADDITIONAL_ALARM_OPTIONS: Final = {0x3D: "head_up", 0x4D: "head_massage_down", 0x6B: "zero_g_2"}
BUTTON_LIGHT_COLORS: Final = {
    (0xFE, 0x99, 0x02): (0xFF, 0xA5, 0x00),
    (0x02, 0xD4, 0xFE): (0x00, 0x7F, 0xFF),
    (0x0D, 0x00, 0xFF): (0x00, 0x00, 0xFF),
    (0xB2, 0x00, 0xB5): (0x8B, 0x00, 0xFF),
}

# (Group, user-facing name, opcode). These layouts take the same key path as
# the preceding W.Silver builds, but some opcodes have a different meaning.
SPECIAL_TAPS: Final = {
    "durn": (("SWING_TOGGLE", "Toggle swing", 0xD8), ("SWING_SLEEP", "Swing sleep", 0x76)),
    "dlrn": (("SWING_TOGGLE", "Toggle swing", 0xD8), ("SWING_MODE", "Cycle swing mode", 0xD6)),
    "djrn": (("TIMING_LEVEL", "Timing levelling", 0xFE),),
    "dkrn": (("TIMING_LEVEL", "Timing levelling", 0xFE),),
}
