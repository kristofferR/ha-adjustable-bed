"""Repeat-alarm selections as reported to Home Assistant by the receiver."""

from __future__ import annotations

from typing import TYPE_CHECKING
from weakref import WeakKeyDictionary

from ...errors import invalid
from .protocol_2141 import toggle_alarm

if TYPE_CHECKING:
    from collections.abc import Sequence

    from ...coordinator import AdjustableBedCoordinator
    from .protocol import RepeatAlarm


# Sequential and release modes discard controllers between calls. Keep the last
# published selection on the physical runtime, outside its public attributes.
_LAST_LIST: WeakKeyDictionary[AdjustableBedCoordinator, tuple[RepeatAlarm, ...]] = (
    WeakKeyDictionary()
)


def remembered_alarm_list(receiver: AdjustableBedCoordinator) -> tuple[RepeatAlarm, ...]:
    return _LAST_LIST.get(receiver, ())


def remember_alarm_list(
    receiver: AdjustableBedCoordinator,
    rows: tuple[RepeatAlarm, ...] | None,
) -> None:
    if rows is None:
        _LAST_LIST.pop(receiver, None)
    else:
        _LAST_LIST[receiver] = rows


def select_alarm_rows(
    rows: Sequence[RepeatAlarm],
    slot: int,
    occurrence: int | None,
    enabled: bool | None,
) -> tuple[RepeatAlarm, ...]:
    matches = tuple(row for row in rows if row.alarm_id == slot)
    if enabled is None:
        if occurrence is not None:
            raise invalid("rmcontrol_alarm_delete_slot")
        if matches:
            return matches
    elif (occurrence is None and len(matches) == 1) or (
        occurrence is not None and 1 <= occurrence <= len(matches)
    ):
        row = matches[(occurrence or 1) - 1]
        frame = toggle_alarm(row, enabled)
        if sum(toggle_alarm(other, enabled) == frame for other in matches) == 1:
            return (row,)
        raise invalid("rmcontrol_alarm_ambiguous_slot")
    raise invalid("rmcontrol_alarm_occurrence")
