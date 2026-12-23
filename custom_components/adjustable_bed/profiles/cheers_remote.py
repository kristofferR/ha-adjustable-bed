"""芝华仕 (CHEERS Bluetooth Bed Remote) 1.0 (1), com.ore.jalon.cheersandroid.

The movement, preset, memory, massage and light words are the two-motor screen
of the ORE comfort-bed apps (``beds/ore_comfort_bed.py``). Only what this app
adds or times differently is here.
"""

from __future__ import annotations

from typing import Final

APP_NAME: Final = "芝华仕 (CHEERS Bluetooth Bed Remote)"
# The motors stop on the zero word; a running preset has its own stop word.
PRESET_STOP: Final = 0x01000000
# Sent while Back down and Foot down are both held, every 100 ms.
RESET_MEMORY: Final = 0xFFFFFFFF
# The gesture has no fixed length. One second of it, like a deliberate long press.
RESET_REFRESHES: Final = 10
MASSAGE_GAP_MS: Final = 50
# A fresh install starts with the 10 minute timer and every slider at 0.
DEFAULT_TIMER_MINUTES: Final = 10
DEFAULT_LEVEL: Final = 0
