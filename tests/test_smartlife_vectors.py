"""Smartlife request, response and stream boundaries."""

from datetime import date, datetime, time

import pytest

from custom_components.adjustable_bed.codec import smartlife as codec
from tests.smartlife_vectors import IOBED_RX, IOBED_TX, MOBILE_RX, MOBILE_TX, MONTHS, TX


def test_requests():
    for name, request, expected in (*TX, *MOBILE_TX, *IOBED_TX):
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


def test_mobile_notifications_at_every_split():
    for day, raw, expected in MOBILE_RX:
        today = date(2026, 1, day)
        reply = raw + b"<AK><CP"
        for i in range(len(reply) + 1):
            stream = codec.Stream(preserve_spaces=True)
            frames = [*stream.feed(reply[:i]), *stream.feed(reply[i:])]
            assert [codec.parse_mobile(f, today) for f in frames] == [expected, ("AK", "", True)], (
                raw
            )
            assert stream.buffer == b"<CP"


def test_iobed_replies_at_every_split():
    for raw, expected in IOBED_RX:
        for i in range(len(raw) + 1):
            stream = codec.Stream(preserve_spaces=True)
            frames = [*stream.feed(raw[:i]), *stream.feed(raw[i:])]
            assert [codec.parse_mobile(f, date(2026, 12, 22)) for f in frames] == expected, raw


def test_iobed_requests_wait_for_the_signal_their_reply_carries():
    signals = {codec.mobile_signal(request) for _, request, _ in IOBED_TX}
    assert signals == {"FVVER", "RR", "AK", "CP", "RS", "BS", "LT", "IN", "AR", "QR"}


def test_private_text_survives_fragments():
    for raw in (b"<QRL80,10,30,60>", b"<ARL01107301111111>", b"<LTR1405>", b"<SSC,Home>"):
        for i in range(1, len(raw)):
            text = codec.PrivateText()
            text.feed(b"<AK>" + raw[:i])
            # The part that completes the frame is private however the start was cut.
            assert text.feed(raw[i:]), (raw, i)
    text = codec.PrivateText()
    assert not any(map(text.feed, (b"<CPL51>", b"<RRLAC>", b"<", b"INCM>", bytes(range(20)))))


def test_mobile_descriptor_and_unsafe_alarm_literals_are_not_commands():
    # The Android descriptor value is submitted by the BLE stack on subscribe.
    assert bytes.fromhex("0100") == (1).to_bytes(2, "little")
    assert all(request.data.startswith(b"<") for _, request, _ in MOBILE_TX)
    for side, at, literal in (
        ("L", time(0), b"<ASL001100000000001>"),
        ("R", time(23, 59), b"<ASR001123590000001>"),
    ):
        # Both signed overflow examples encode the unallocated index literally.
        assert f"<AS{side}0011{at:%H%M}0000001>".encode() == literal
        with pytest.raises(ValueError):
            codec.Alarm(side, 0, True, at, (6,)).write()


@pytest.mark.parametrize(
    ("packet", "events", "tail"),
    [
        (b"noise<AK><DR0><DS><PR><QR1,2><x><AK><CP", [("AK", "", True)], b"<CP"),
        (b"noise<AK><CP<L1><AK><RS", [("CP", "R", (0, True)), ("AK", "", True)], b"<RS"),
    ],
)
def test_mobile_noise_does_not_resync_on_open_brackets(packet, events, tail):
    stream = codec.Stream(preserve_spaces=True)
    replies = [codec.parse_mobile(f, date(2026, 1, 2)) for f in stream.feed(packet)]
    assert [v for v in replies if v] == events
    assert stream.buffer == tail
