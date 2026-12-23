"""SleepyQ frames, reports and app rules against the frozen report."""

import itertools

import pytest

from custom_components.adjustable_bed.codec import shus as plain
from custom_components.adjustable_bed.codec import sleepyq as wire
from custom_components.adjustable_bed.codec.stareep_mi import frame as stareep_frame
from custom_components.adjustable_bed.codec.stareep_mi import unseal
from custom_components.adjustable_bed.profiles import sleepyq as app
from tests import sleepyq_vectors as v


@pytest.mark.parametrize(("name", "frame", "literal"), v.COMMANDS)
def test_commands(name, frame, literal):
    assert frame.hex() == literal, name


def test_every_frozen_command_is_here():
    assert len({name for name, *_ in v.COMMANDS}) == 81


def test_a_dropped_zero_byte_never_shortens_a_lift_target():
    """The app loses 32 of its 9,261 lift targets. Ours all have full frames."""
    unsent = {bytes.fromhex(target) for target in v.UNSENT}
    assert len(unsent) == 32
    for head, foot, right in itertools.product(range(21), repeat=3):
        frame = wire.lift(head, foot, right, foot)
        assert len(frame) == 21
        assert (frame[3] == 0) is (bytes((head, foot, right, foot)) in unsent)


@pytest.mark.parametrize(("frame", "text"), v.REPORTS)
@pytest.mark.parametrize("size", [20, 244])
def test_reports(frame, text, size):
    data, expected = bytes.fromhex(frame), bytes.fromhex(text)
    stream, records = wire.Stream(), []
    for start in range(0, len(data), size):
        records += stream.feed(data[start : start + size])
    joined = b"".join(bytes((len(value) + 2, kind)) + value for kind, value in records)
    assert joined == expected[1:]


def test_a_new_header_replaces_an_unfinished_frame():
    stream = wire.Stream()
    frame = wire.mode(4)
    assert stream.feed(b"\x01\x02") == ()
    assert stream.feed(frame[:20]) == ()
    assert stream.feed(frame[:20]) == ()
    assert stream.feed(frame[20:]) == ((wire.Record.MODE, b"\x04"),)
    assert stream.feed(frame[20:]) == ()
    assert stream.feed(frame + frame) == ((wire.Record.MODE, b"\x04"),) * 2


def test_the_envelope_needs_this_app_s_key():
    theirs = stareep_frame(b"\x19\x04")
    assert wire.Stream().feed(theirs) == ()
    assert unseal(wire.mode(4), wire._CIPHER) == ((0x19, b"\x04"),)


@pytest.mark.parametrize("number", ["", "abc", "-13800000000", "4294967295", "1099511627776", "１３８"])
def test_an_account_that_does_not_fill_five_bytes(number):
    with pytest.raises(ValueError):
        wire.account(number)


def test_firmness_table():
    assert len(v.FIRMNESS) == 160
    for sex, weight, height, levels in v.FIRMNESS:
        assert app.firmness(sex, weight, height) == levels


def test_plain_reports():
    stream, found = plain.Stream(), []
    for frame in (
        "bb1231010214190a0f1e2301480f00000100",
        "bb133103000000000050110000000000000000",
        "bb12310506140714030c00010000071e1f00",
        "bb0d31060102030405060507ff",
    ):
        found += stream.feed(bytes.fromhex(frame))
    body, vitals, settings, waist = found
    assert (body.heart, body.breath, vitals.heart, vitals.breath) == (72, 15, 80, 17)
    assert settings.positions == (6, 20, 7, 20) and settings.mode == 3
    assert (settings.inflation.hour, settings.inflation.minute) == (12, 0)
    assert waist.anti_snore == 5


@pytest.mark.parametrize(
    ("name", "encrypted"),
    [
        ("XG0B44-1", True),
        ("XG0B_1", False),
        ("XG0B-A_1", False),
        ("XL01_1", True),
        ("XL02", True),
        ("DR-1", False),
        ("XG0B1", False),
    ],
)
def test_the_name_selects_the_protocol(name, encrypted):
    assert app.encrypted(name) is encrypted


def test_names_select_zones_and_strengths():
    assert app.zones("XG0B44-1") == ("shoulder", "waist")
    assert app.zones("XG0B45-1") == app.zones(None) == app.ZONES
    assert app.short_zones("XL03-1") and not app.short_zones("XG0B-1")
    assert dict(app.snore_strengths("XL03-1")) == {"low": 3, "medium": 3, "high": 4}
    assert app.snore_strengths("XG0B-1") == {"low": 3, "medium": 5, "high": 7}
