"""Shared controller-state keys for Malouf bed controllers."""

from __future__ import annotations

from typing import Final

from ...controller_state import StateKey

MASSAGE_REMAINING_MINUTES: Final = StateKey[int | None]("massage_remaining_minutes")

# Passive OKIN-BLE (FFE4) links have no status query and take ~4.0-4.5 s after
# notification subscription before streaming periodic F4 FE 16 status frames.
LEGACY_LIGHT_REPORT_WAIT_SECONDS: Final = 6.0

# Periodic background poll interval and offline state retention TTL so the
# stateful light switch stays responsive between short BLE sessions without
# holding the link open against the vendor phone apps.
LIGHT_STATE_POLL_INTERVAL_SECONDS: Final = 45.0
LIGHT_STATE_RETENTION_SECONDS: Final = 180.0

# Legacy OKIN streams F4 FE 16 every ~100 ms and takes ~150-250 ms after a
# toggle write before the telemetry bit flips; ignore stale in-flight frames
# during this brief settle window to avoid UI bounce.
LEGACY_LIGHT_TOGGLE_SETTLE_SECONDS: Final = 0.35
