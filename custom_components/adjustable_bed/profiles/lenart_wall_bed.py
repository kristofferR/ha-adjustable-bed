"""Lenart Electric Bed Concept 2.0.0 (11), ``pl.sevencomp.wallbed.wallbed_app``.

The app accepts a second name, that of a phone model, which is a developer
leftover: every phone of that model would be offered as a wall bed.
"""

from typing import Final

# The whole, case-sensitive Bluetooth name.
NAME: Final = "lenart-wallbed"
CONTROLLER_VERSION: Final = 101
"""The app opens its controls for this version only."""
MAX_EVENTS: Final = 512
EVENT_ATTEMPTS: Final = 3
EVENT_RETRY_SECONDS: Final = 0.1
