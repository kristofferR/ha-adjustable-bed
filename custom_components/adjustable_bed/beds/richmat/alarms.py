"""Slot selection shared by the My Side and Dream Sense repeat-alarm editors."""

from collections.abc import Collection


def next_repeat_alarm_slot(occupied: Collection[int]) -> int | None:
    """Return the first free app slot, or None if all seven are occupied."""
    return next((slot for slot in range(1, 8) if slot not in occupied), None)
