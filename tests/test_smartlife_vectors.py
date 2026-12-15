"""Smartlife request, response and stream boundaries."""

from datetime import date, datetime

import pytest

from custom_components.adjustable_bed.codec import smartlife as codec
from tests.smartlife_vectors import MONTHS, TX


def test_requests():
    for name, request, expected in TX:
        assert request.data == expected, name


@pytest.mark.parametrize(("local", "frame", "first"), MONTHS)
def test_one_based_calendar_carry(local, frame, first):
    assert frame.startswith(codec.coverage(True).prefix)
    count = codec.parse(frame, cow=False, matched=True)
    assert isinstance(count, int)
    assert codec.first_date(datetime.fromisoformat(local), True, count).isoformat() == first


def test_frames():
    stream = codec.Stream()
    assert not list(stream.feed(b"<CP L"))
    assert list(stream.feed(b"50><RRLAC>")) == ["<CPL50>", "<RRLAC>"]
    assert list(stream.feed(b"junk<CPL50>" + b"<" * 100 + b"OK><AK>")) == ["<AK>"]
    for frame, value in (
        ("<CPR>", None),
        ("<CHC61>", (6, 1)),
        ("<CZ123456789123101>", tuple(map(int, "123456789123101"))),
        ("<UZ234123456789123>", tuple(map(int, "234123456789123"))),
        ("<PRL005,099,150,185>", (5, 99, 150, 150)),
        ("<RRLAC>", "activating"),
        ("<RRRFN>", "finishing"),
        ("<RSC05>", 5),
        ("<RXL1>", True),
        ("<OSEN>", True),
        ("<INAC>", True),
        ("<LTRE>", True),
        ("<FVabc123def456>", "1.2.3 / 4.5.6"),
    ):
        assert codec.parse(frame, cow=True, matched=True) == value
    assert codec.parse("<BSROT>", cow=True, matched=True) == 1
    assert codec.parse("<BSROT>", cow=True, matched=False) == 0
    assert codec.parse("<UZ234123456789123>", cow=True, matched=False) is None


@pytest.mark.parametrize("order", [(0, 1, 0, 2, 3), (0, 1, 2, 1, 3), (0, 1, 2, 3, 0)])
def test_turn_history_keeps_day_on_retransmission(order):
    day = date(2026, 12, 15)
    stream = codec.TurnStream("L", day, day)
    parts = ("026121500010203", "104050607080910", "211121314151617", "318192021222399")
    stream.feed("<DGLS>")
    for index in order:
        stream.feed(f"<DGL{parts[index]}>")
    assert stream.feed("<DGLE>")
    assert stream.records[day] == list(range(24))
    assert stream.complete == {day}
