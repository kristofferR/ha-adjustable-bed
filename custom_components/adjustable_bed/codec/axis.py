"""Axis model flag and raw status alongside the shared Keeson P2 key carrier."""

from __future__ import annotations

from dataclasses import dataclass


def model_flag(enabled: bool) -> bytes:
    """Build the flag attempted before the first status query."""
    return bytes((0x03, 0x06, 0x10, 0xB7, int(enabled)))


@dataclass(frozen=True, slots=True)
class Status:
    timer_seconds: int
    timer_indicator_minutes: int
    light: bool | None


def status(data: bytes) -> Status | None:
    """Interpret one Mancini or Rio 5.0 notification at the app's raw offsets."""
    if len(data) < 5:
        return None
    seconds = int.from_bytes(data[3:5], "big")
    minutes = seconds // 60
    indicator = 0 if minutes == 0 else min(30, ((minutes + 9) // 10) * 10)
    return Status(seconds, indicator, bool(data[12] & 1) if len(data) > 12 else None)
