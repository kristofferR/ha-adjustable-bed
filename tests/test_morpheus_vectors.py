"""Morpheus Bed app vectors, with paired receive cases from the scoped recheck."""

from datetime import datetime

import pytest

from custom_components.adjustable_bed.beds.smartbed.receive import Parser as SmartBedParser
from custom_components.adjustable_bed.codec import okin_nframe as codec
from custom_components.adjustable_bed.profiles import morpheus as app
from custom_components.adjustable_bed.profiles import smartbed, ultramatic

CONTROLS = {
    "Head up": "05 02 00 00 00 01 01",
    "Head down": "05 02 00 00 00 02 01",
    "Foot up": "05 02 00 00 00 04 01",
    "Foot down": "05 02 00 00 00 08 01",
    "Flat": "05 02 08 00 00 00 01",
    "Zero gravity": "05 02 00 00 10 00 01",
    "Anti-snore": "05 02 00 00 80 00 01",
    "Reading": "05 02 00 00 20 00 01",
    "TV": "05 02 00 00 40 00 01",
    "Memory 1": "05 02 00 01 00 00 01",
    "Toggle under-bed light": "05 02 00 02 00 00 01",
    "Cycle massage timer": "05 02 00 00 02 00 01",
    "Increase massage intensity": "05 02 00 00 0c 00 01",
    "Decrease massage intensity": "05 02 01 80 00 00 01",
    "Next massage mode": "05 02 10 00 00 00 01",
    "Previous massage mode": "05 02 04 00 00 00 01",
    "Toggle massage": "05 02 00 00 01 00 01",
    "Reset memory chord": "05 02 08 00 10 00 01",
}


def test_default_selector_controls_match_the_frozen_catalog():
    assert {action: app.control_frame(action) for action in app.CONTROLS} == {
        action: bytes.fromhex(expected) for action, expected in CONTROLS.items()
    }


def test_global_release_and_requests():
    assert bytes.fromhex("05 02 00 00 00 00 00") == app.STOP
    assert app.RELEASE_MS == 100
    assert app.REFRESH_MS == 300
    assert bytes.fromhex("00 b0") == app.MASSAGE_QUERY
    assert bytes.fromhex("00 c0") == app.ALARM_QUERY


@pytest.mark.parametrize(
    ("selector", "expected"),
    [(0, "05 02 00 00 00 01 00"), (2, "05 02 00 00 00 01 02")],
)
def test_unexposed_builder_tails_round_trip_through_shared_codec(selector, expected):
    # Selector key 2 and the frozen unmapped branch both produce tail 0.
    assert codec.frame40(1, selector) == bytes.fromhex(expected)


@pytest.mark.parametrize(
    ("local_time", "expected"),
    [
        (datetime(2026, 12, 1, 7, 8, 9), "07 04 02 01 07 08 09 1a 0c"),
        (datetime(2028, 1, 2, 23, 59, 58), "07 04 00 02 17 3b 3a 1c 01"),
    ],
)
def test_clock_uses_morpheus_field_order(local_time, expected):
    assert app.clock_frame(local_time) == bytes.fromhex(expected)


@pytest.mark.parametrize(
    ("mask", "wake", "hour", "minute", "enabled", "expected"),
    [
        (0x3E, "zero_g", 7, 30, True, "07 05 3e 01 07 1e 00 00 01"),
        (0x06, "none", 22, 15, False, "07 05 06 00 16 0f 00 01 01"),
        (0x80, "massage", 23, 31, True, "07 05 40 08 17 1f 00 00 01"),
        (0x80, "reading", 23, 30, True, "07 05 01 02 17 1e 00 00 01"),
        (0x80, "flat", 7, 0, True, "07 05 01 09 07 00 00 00 01"),
    ],
    ids=["recurring", "disabled", "once-today", "once-equal", "once-past"],
)
def test_alarm_builder(mask, wake, hour, minute, enabled, expected):
    saturday = datetime(2026, 12, 5, 23, 30)
    assert app.alarm_frame(
        mask, wake, hour, minute, enabled=enabled, now=saturday
    ) == bytes.fromhex(expected)


def test_alarm_editor_retains_bit_seven_when_days_are_selected():
    assert app.alarm_repeat(()) == 0x80
    assert app.alarm_repeat((0, 1, 2, 3, 4)) == 0xBE
    assert app.alarm_repeat(tuple(range(7))) == 0xFF


@pytest.mark.parametrize(
    ("selector", "packet", "expected"),
    [
        (1, "a5 0b 0e 01 02 58 04 06 00 00 00 00 00 00 00 00 00", app.MassageStatus(1, 1, 4, 3)),
        (1, "a5 0b 0e 02 07 09 01 00 00 00 01 04 b1 05 03 00 00", app.MassageStatus(1, 3, 5, 2)),
        (2, "a5 0b 0e 01 02 58 04 06 00 00 00 00 00 00 00 00 00", app.MassageStatus(1, 1, 4, 3)),
        (
            1,
            "a5 0c 0e 01 04 03 07 1e 00 01 00 00 00 00 00 00 00",
            app.AlarmStatus(1, 4, 3, 7, 30, True),
        ),
        (
            0,
            "a5 0c 0e 01 04 03 07 1e 00 01 02 04 03 07 1e 00 01",
            app.AlarmStatus(1, 4, 3, 7, 30, True),
        ),
        (0, "a5 0c 0e 01 04 03 07 1e 00 01 02 05 03 07 1e 00 01", None),
        (
            1,
            "ed 80 03 01 81 08 06 04 00 00 00 00 00 00 00 00 00",
            app.AlarmStatus(1, 129, 8, 6, 4, False),
        ),
        (1, "a5 0c 0e 01 00 03 07 1e 00 01 00 00 00 00 00 00 00", None),
    ],
    ids=[
        "single-box",
        "matched-second",
        "zero-id-selects-first",
        "alarm",
        "alarm-equal-pair",
        "alarm-different-raw-repeat",
        "alternate-alarm",
        "alarm-ui-default",
    ],
)
def test_received_records_without_synthesized_display_state(selector, packet, expected):
    assert app.StatusParser(selector).feed(bytes.fromhex(packet)) == expected


@pytest.mark.parametrize(
    ("records", "expected"),
    [
        ("01 01 10 03 03 00 00 02 02 10 03 03 00 00", None),
        ("01 01 10 03 03 00 00 02 03 10 03 03 00 00", None),
        ("01 01 10 03 03 00 00 02 02 11 03 03 00 00", None),
        ("01 01 10 03 03 00 00 02 01 11 03 03 00 00", app.MassageStatus(1, 1, 3, 2)),
        ("01 02 58 03 03 00 00 02 02 59 03 03 00 00", None),
        ("01 01 10 03 03 00 00 02 01 10 03 03 00 01", None),
        ("02 01 10 03 03 00 00 01 01 10 03 03 00 00", app.MassageStatus(2, 1, 3, 2)),
        ("01 01 10 03 03 00 00 01 01 10 03 03 00 00", None),
    ],
    ids=[
        "recheck-high-byte",
        "sealed-bucket-mismatch",
        "sealed-low-mismatch",
        "recheck-low-byte-same-bucket",
        "recheck-bucket-boundary",
        "recheck-suffix",
        "reversed-ids",
        "same-id",
    ],
)
def test_paired_massage_checks_raw_high_byte_and_bucketed_low_byte(records, expected):
    packet = bytes.fromhex(f"a5 0b 0e {records}")
    assert app.StatusParser(selector=0).feed(packet) == expected


@pytest.mark.parametrize(
    ("timer", "bucket"),
    [(0, 0), (1, 1), (600, 1), (601, 2), (1200, 2), (1201, 3), (1800, 3), (1801, 0)],
)
def test_massage_receive_timer_boundaries(timer, bucket):
    packet = bytes.fromhex(f"a5 0b 0e 01 {timer:04x} 03 03 00 00 00 00 00 00 00 00 00")
    status = app.StatusParser().feed(packet)
    assert isinstance(status, app.MassageStatus)
    assert status.timer_bucket == bucket
    assert status.timer_minutes == bucket * 10
    assert status.active is bool(bucket)


def test_fragment_consumes_one_eligible_chunk_and_rejects_truncated_report():
    parser = app.StatusParser()
    fragment = bytes.fromhex("00 fe 16") + bytes(17)
    report = bytes.fromhex("a5 0b 0e 01 02 58 04 06 00 00 00 00 00 00 00 00 00")
    assert parser.feed(fragment) is None
    assert parser.feed(bytes.fromhex("01 02 03")) is None
    assert parser.feed(report[:-1]) is None
    assert parser.feed(fragment) is None
    assert parser.feed(bytes.fromhex("a5 0b")) is None
    assert parser.feed(report) is None
    assert parser.feed(report) == app.MassageStatus(1, 1, 4, 3)


def test_other_uart_apps_share_requests_and_accept_morpheus_status_headers():
    assert "Smartbed237004683".casefold().startswith(app.PLATFORM_NAME_PREFIX)  # Lucid L600
    cb24 = smartbed.PROFILES["cb24"]
    assert cb24.encode(smartbed.Function.HEAD, 1) == bytes.fromhex("05 02 00 00 00 01 00")
    assert cb24.encode(smartbed.Function.MASSAGE, 5) == app.MASSAGE_QUERY
    assert cb24.encode(smartbed.Function.ALARM) == app.ALARM_QUERY
    assert cb24.encode(smartbed.Function.STOP) == app.STOP
    assert {app.MASSAGE_HEADER, *app.ALARM_HEADERS} == ultramatic.HEADERS

    packet = bytes.fromhex("a5 0b 0e 01 01 10 03 03 00 00 00 00 00 00 00 00 00")
    parser = SmartBedParser("cb24")
    assert parser.profile_only(packet)
    assert parser.state.head_intensity == 2
    assert app.StatusParser().feed(packet) == app.MassageStatus(1, 1, 3, 2)
