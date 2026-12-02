"""Jerome C3 1.8 (7), com.customatic.jeromesContempo3."""

from dataclasses import replace
from typing import Final

from ..codec.okin_5a import command
from .rize_contempo_iii import RIZE_CONTEMPO_III

# The signed Jerome catalog reproduces every Contempo III frame and adds one
# discrete command. The shared refresh and session behavior also match.
JEROME_C3: Final = replace(
    RIZE_CONTEMPO_III,
    key="jerome_c3",
    frames={**RIZE_CONTEMPO_III.frames, "massage_on": command(0x51)},
)
