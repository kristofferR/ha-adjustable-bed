"""Encode the independent OKIN motion Bed literals through the Keeson codec."""

from custom_components.adjustable_bed.codec import keeson as codec
from custom_components.adjustable_bed.profiles import okin_coway as app
from tests.okin_coway_vectors import ALARMS, CLOCKS, DISABLE, END_REPORT, QUERY, REMOTE


def test_remote_clicks_holds_and_release():
    words = {
        **app.MOVES,
        **{key: word for key, (word, _) in app.PRESETS.items()},
        **{f"memory_{slot}": word for slot, word in app.PROFILE.memory.items()},
        **{f"hold_{key}": word for key, word in app.HELD.items()},
        "stop": codec.RELEASE,
    }
    assert {key: app.remote(word).hex() for key, word in words.items()} == REMOTE


def test_clock_alarm_and_report_service():
    assert (app.QUERY.hex(), app.END_REPORT.hex(), app.DISABLE.hex()) == (QUERY, END_REPORT, DISABLE)
    for now, frame in CLOCKS:
        assert codec.clock(now).hex() == frame
    for wake, hour, minute, days, now, frame in ALARMS:
        assert app.alarm_frame(hour, minute, days, wake, now).hex() == frame
