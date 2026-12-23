"""When an alarm goes off: countdowns and the weekday of a one-time alarm."""

from __future__ import annotations

from datetime import datetime
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest

from custom_components.adjustable_bed.alarm import countdown_minutes
from custom_components.adjustable_bed.beds.casper_base.protocol import alarm_countdown
from custom_components.adjustable_bed.beds.serenity.jobs import alarm_frame
from custom_components.adjustable_bed.const import BED_TYPE_JOBS
from custom_components.adjustable_bed.profiles.symphony import alarm_week
from tests.alarm_helpers import call_set_alarm
from tests.hold_lease_wire import virtual_clock
from tests.test_jobs import jobs, written

OSLO = ZoneInfo("Europe/Oslo")


@pytest.mark.parametrize(
    ("now", "hour", "minute", "expected"),
    [
        ("2026-12-01 22:00:59", 7, 0, 9 * 60),
        ("2026-12-01 23:59:59", 0, 0, 1),
        ("2026-12-01 22:00:00", 22, 0, 24 * 60),
        # The clocks go back during the first night and forward during the second.
        ("2026-10-24 22:00:00", 7, 0, 10 * 60),
        ("2026-03-28 22:00:00", 7, 0, 8 * 60),
    ],
)
def test_countdown_reaches_the_chosen_local_time(now, hour, minute, expected):
    local = datetime.fromisoformat(now).replace(tzinfo=OSLO)
    assert countdown_minutes(local.replace(hour=hour, minute=minute), local) == expected
    assert alarm_countdown(hour, minute, local) == expected


@pytest.mark.parametrize(
    ("now", "day"),
    [
        ("2026-12-19 22:00", 0x01),  # Saturday evening: Sunday morning.
        ("2026-12-20 05:00", 0x01),  # Sunday, still ahead.
        ("2026-12-20 22:00", 0x02),
        ("2026-12-26 05:00", 0x40),
    ],
)
async def test_one_time_alarm_names_the_day_it_goes_off(hass, now, day):
    local = datetime.fromisoformat(now).replace(tzinfo=OSLO)
    assert alarm_week(0, local.replace(hour=7, minute=30), local) == day

    controller = jobs("mode1")
    with virtual_clock(), patch("homeassistant.util.dt.now", return_value=local):
        await call_set_alarm(
            hass,
            controller,
            {"enabled": True, "slot": 2, "time": "07:30", "wake_action": "none"},
            bed_type=BED_TYPE_JOBS,
        )
    assert written(controller)[0] == alarm_frame("wake", day, 0, 7, 30).hex()
