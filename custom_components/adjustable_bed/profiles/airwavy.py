"""AirWavy 1.2: name rule and timing. The app has one layout and no models."""

from __future__ import annotations

from typing import Final

NAME: Final = "AIRWAVY"

# Seconds.
HELLO_DELAY: Final = 0.2
HELLO_INTERVAL: Final = 2
# The app repeats its hello for as long as it runs. A connection attempt must end.
HELLO_ATTEMPTS: Final = 5
PUMP_DELAY: Final = 0.6
# How long a running pump gets to confirm POFF before a new target is refused.
PUMP_STOP_WAIT: Final = 5

SOURCES: Final = ("USB", "Bluetooth")
