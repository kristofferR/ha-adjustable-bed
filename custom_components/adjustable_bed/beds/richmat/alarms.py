"""Slot selection shared by the My Side and Dream Sense repeat-alarm editors."""

import asyncio
from collections.abc import Callable, Collection
from typing import Final

from ..cancellation import cancellable

LIST_SETTLE_S: Final = 2


def next_repeat_alarm_slot(occupied: Collection[int]) -> int | None:
    """Return the first free app slot, or None if all seven are occupied."""
    return next((slot for slot in range(1, 8) if slot not in occupied), None)


async def alarm_list_settled(revision: Callable[[], int], cancel: asyncio.Event) -> None:
    """Wait until the bed stops listing its alarms.

    The list has no end marker and an empty one no reply, so silence ends it.
    ``revision`` changes with every record.
    """
    for _slot in range(8):
        before = revision()
        await cancellable(asyncio.sleep(LIST_SETTLE_S), cancel)
        if revision() == before:
            return
