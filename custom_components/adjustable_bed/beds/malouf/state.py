"""Shared controller-state keys for Malouf bed controllers."""

from __future__ import annotations

from typing import Final

from ...controller_state import StateKey

MASSAGE_REMAINING_MINUTES: Final = StateKey[int | None]("massage_remaining_minutes")
# OKIN telemetry reports massage time in 10-minute buckets (30/20/10/0).
MASSAGE_COUNTDOWN_BUCKET_MINUTES: Final = 10

# Passive OKIN-BLE (FFE4) links have no status query and take ~4.0-4.5 s after
# notification subscription before streaming periodic F4 FE 16 status frames.
LEGACY_LIGHT_REPORT_WAIT_SECONDS: Final = 6.0

# How often to ask for light and massage state while a link is already open.
STATUS_QUERY_INTERVAL_SECONDS: Final = 45.0
# How long the last report stays shown after the link closes.
LIGHT_STATE_RETENTION_SECONDS: Final = 180.0

# A report this soon after a toggle may predate it. Legacy OKIN streams F4 FE 16
# every ~100 ms and flips its bit ~150-250 ms after the write, so a stale frame
# is ignored. A route that can be asked is asked again before the next toggle.
LIGHT_TOGGLE_SETTLE_SECONDS: Final = 0.35
