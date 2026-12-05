"""Minamoto Bed 1.1.4 control and alarm-query profiles."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Final

from ..codec import keeson, okin_nframe

if TYPE_CHECKING:
    from ..alarm import AlarmRequest

CONTROL_WORDS: Final = {
    "stop": 0,
    "head_up": 1,
    "head_down": 2,
    "foot_up": 4,
    "foot_down": 8,
    "flat": 0x08000000,
    "tv": 0x4000,
    "anti_snore": 0x8000,
    "zero_g": 0x1000,
    "memory_1": 0x10000,
}
MEMORY_2: Final = {"p1": 0x40000, "p2": 0x2000}
MOTOR_HOLDS: Final = {"back": ("head_up", "head_down"), "legs": ("foot_up", "foot_down")}
PRESET_HOLDS: Final = ("flat", "zero_g", "tv", "anti_snore")
HOLD_CONTROLS: Final = (*MOTOR_HOLDS["back"], *MOTOR_HOLDS["legs"], *PRESET_HOLDS)
REFRESH_INTERVAL: Final = 0.3
RELEASE_OFFSETS: Final = (0.1, 0.4)
QUERY_GAP: Final = 0.3
ALARM_REQUERY_DELAY: Final = 0.3
MEMORY_SAVE_MS: Final = 5000
P1_ALARM_MODES: Final = {"memory_1": 0x11, "memory_2": 0x13}
P2_ALARM_MODES: Final = {"memory_1": 0x05, "memory_2": 0x06}


@dataclass(frozen=True, slots=True)
class AlarmReport:
    """Alarm fields as reported by the receiver, before app-local overlays."""

    slot: int
    hour: int
    minute: int
    weekdays: int
    mode: int
    enabled: bool


def control_frame(route: str, action: str) -> bytes:
    """Encode one explicit route's position command."""
    word = MEMORY_2[route] if action == "memory_2" else CONTROL_WORDS[action]
    if route == "p1":
        return keeson.frame(word, header=0xE6, side=0)
    return okin_nframe.frame40(word)


def clock_frame(route: str, now: datetime) -> bytes:
    """Encode Home Assistant's local clock using the selected route's date fields."""
    if route == "p1":
        return keeson.clock(now)
    return okin_nframe.clock((
        (now.year - 2000) & 0xFF, now.month, now.day, now.isoweekday(),
        now.hour, now.minute, now.second,
    ))


def query_frames(route: str) -> tuple[bytes, ...]:
    """Return the alarm list's single manager query."""
    if route == "p1":
        return (keeson.checked(bytes.fromhex("e18003")),)
    return (okin_nframe.request(0xC0), okin_nframe.request(0xD0))


def alarm_weekdays(alarm: AlarmRequest) -> int:
    """Encode recurring days or the next local day for the app's once mode."""
    if alarm.weekdays:
        return 0x80 | sum({1 << ((day + 1) % 7) for day in alarm.weekdays})
    now = alarm.reference_time
    target = now.replace(hour=alarm.hour, minute=alarm.minute, second=0, microsecond=0)
    elapsed = now - target
    nonexistent = False
    if now.tzinfo is not None:
        target_utc = target.astimezone(UTC)
        elapsed = now.astimezone(UTC) - target_utc
        nonexistent = target_utc.astimezone(now.tzinfo).replace(tzinfo=None) != target.replace(tzinfo=None)
    if nonexistent or elapsed >= timedelta(milliseconds=1):
        target += timedelta(days=1)
    return 1 << (target.isoweekday() % 7)


def alarm_target(route: str, alarm: AlarmRequest) -> AlarmReport:
    """Map a request to the selected receiver's alarm fields."""
    if not alarm.enabled:
        return AlarmReport(alarm.slot, 0, 0, 0, 0, False)
    modes = P1_ALARM_MODES if route == "p1" else P2_ALARM_MODES
    return AlarmReport(
        alarm.slot, alarm.hour, alarm.minute, alarm_weekdays(alarm), modes[alarm.wake_action], True,
    )


def p1_alarm_frame(target: AlarmReport, sibling: AlarmReport) -> bytes:
    """Write the regular receiver's full table, preserving the untouched slot."""
    records = sorted((target, sibling), key=lambda report: report.slot)
    return keeson.alarm_table(3, bytes(
        value for report in records for value in (
            report.hour, report.minute, report.weekdays if report.enabled else 0, report.mode,
        )
    ))


def p2_alarm_frame(target: AlarmReport) -> bytes:
    """Encode Minamoto's independent slot write (opcodes 05 and 07)."""
    fields = (
        (target.weekdays, target.mode, target.hour, target.minute, 0, 1, 1)
        if target.enabled else (0,) * 7
    )
    return okin_nframe.record({1: 0x05, 2: 0x07}[target.slot], fields)


def alarm_reports(route: str, data: bytes) -> tuple[AlarmReport, ...]:
    """Decode only the fields read by the selected route's alarm observers."""
    if route == "p1":
        if len(data) < 11 or not data.startswith(b"\xed\x80\x03"):
            return ()
        reports = []
        for slot, offset in ((1, 3), (2, 7)):
            hour, minute, weekdays, mode = data[offset:offset + 4]
            reports.append(AlarmReport(slot, hour, minute, weekdays, mode, weekdays not in (0, 0x80)))
        return tuple(reports)
    # The app compares the third byte with 0x0e. Ten bytes cover all field reads.
    if len(data) < 10 or data[:3] not in (b"\xa5\x0c\x0e", b"\xa5\x0d\x0e"):
        return ()
    weekdays, mode, hour, minute = data[4:8]
    opened = data[9]
    enabled = opened > 1 or (opened == 1 and any((weekdays, mode, hour, minute)))
    return (AlarmReport(data[1] - 0x0B, hour, minute, weekdays, mode, enabled),)
