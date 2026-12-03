"""Direct BLE controls from LUFFABENZPRO3 1.0 (1)."""

from datetime import datetime
from typing import Final

from ..alarm import AlarmRequest
from ..codec import keeson as codec
from ..execution import ExecutionCapabilities

MOVES: Final = {
    "back_up": codec.HEAD_UP,
    "back_down": codec.HEAD_DOWN,
    "legs_up": codec.FOOT_UP,
    "legs_down": codec.FOOT_DOWN,
}
EXECUTION: Final = ExecutionCapabilities(hold="stream", hold_controls=frozenset(MOVES))
FLAT: Final = 0x01000002
MEMORY: Final = {1: 0x01000001, 2: 0x01000003, 3: 0x01000004, 4: 0x01000008}
SAVE_MEMORY: Final = {1: 0x20000001, 2: 0x20000003, 3: 0x20000004, 4: 0x20000008}
SAVE_FLAT: Final = 0x21000012
POSITION_STOP: Final = 0x01000000
MASSAGE_LEVEL: Final = {level: 0x10000010 + level for level in range(4)}
MASSAGE_TYPE: Final = {f"type_{level}": 0x10000020 + level for level in range(1, 4)}
LIGHT: Final = {False: 0x31000000, True: 0x31000001}
REGULAR_SLEEP: Final = {True: 0x40000001, False: 0x40000002}
SLEEP_DURATION: Final = {"30": 0x40000003, "60": 0x40000004, "90": 0x40000005}
YOGA: Final = 0x40000006
RELEASE_ATTEMPTS: Final = 2
SAVE_ATTEMPTS: Final = 2
ALARM_ATTEMPTS: Final = 2


def alarm_mask(alarm: AlarmRequest) -> int:
    """Select the repeat days or the next occurrence at minute precision."""
    if not alarm.enabled:
        return 0
    if alarm.weekdays:
        return 0x80 | sum(1 << ((day + 1) % 7) for day in set(alarm.weekdays))
    now = alarm.reference_time
    tomorrow = (alarm.hour, alarm.minute) <= (now.hour, now.minute)
    return 1 << ((now.isoweekday() + tomorrow) % 7)


def alarm_frame(alarm: AlarmRequest, mask: int, now: datetime) -> bytes:
    """Build one receiver alarm write with the current local clock."""
    return codec.bedding_alarm((
        now.second, now.minute, now.hour, alarm.minute if alarm.enabled else 0,
        alarm.hour if alarm.enabled else 0, now.isoweekday() % 7, mask, 0x11, 0x11, 0xFF,
    ))
