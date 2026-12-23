"""Sofasis Home 1.1.5 (com.sofasis.relaykit1) and Sofasis Home Bluetooth 1.1.4 (com.sofasis.ble).

Both apps send the same frames with the same timing. The furniture type that
Sofasis Home asks for only changes its drawing.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from typing import Final

from ..execution import ExecutionCapabilities

# Both apps read the start of the Bluetooth name in any case.
NAME: Final = "SofasisBLE"
# A held button writes one start frame and STOP on release.
EXECUTION: Final = ExecutionCapabilities(hold="latched")
# The apps stop a motor themselves this long after its start frame.
MAX_RUN_MS: Final = 30_000
# "Open" or "Close" without a hold: the apps' voice run. A unit that measures
# motor current stops at the end of travel, so its run has no duration.
RUN_MS: Final = 8_000
# The apps' own STOP follows a timed run after this margin.
STOP_MARGIN_MS: Final = 1_000
# A start frame's acknowledgement is expected within this time. Until then a
# reply can still belong to the movement before it.
ACK_WINDOW_S: Final = 1.5
# How much longer than the time since its start frame a reported run may be.
RUN_TOLERANCE_MS: Final = 500
RETRY_S: Final = 0.15
LIST_REPLY_S: Final = 2.0
# The apps ask for the list every 5 s on screen. Motor events arrive on their own.
POLL_S: Final = 30.0

MAIN: Final = "main"
# Entry data key of the additional units, in the order they were first reported.
CONF_UNITS: Final = "sofasis_units"


def unit_key(mac: str) -> str:
    """A stable entity key for one additional unit that does not spell out its address."""
    return f"unit_{hashlib.sha256(mac.encode()).hexdigest()[:8]}"


def stored_units(snapshot: Mapping[str, object] | None) -> list[str]:
    """The additional units of a saved list."""
    units = snapshot.get(CONF_UNITS) if snapshot else None
    return [mac for mac in units if isinstance(mac, str)] if isinstance(units, list) else []
