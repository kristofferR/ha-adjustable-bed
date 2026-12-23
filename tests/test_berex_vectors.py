"""BEREX frames, replies, framing and product IDs."""

import pytest

from custom_components.adjustable_bed.codec import king_care as wire
from custom_components.adjustable_bed.codec.smartlife import Stream
from custom_components.adjustable_bed.profiles import berex, smartlife
from tests import berex_vectors as v


def test_requests():
    assert len(v.TX) == 75
    for name, request, literal in v.TX:
        assert request.data == literal, name


@pytest.mark.parametrize(("name", "frame", "combined", "replies"), v.RX)
def test_replies(name, frame, combined, replies):
    stream = Stream()
    data = frame.encode()
    assert not list(stream.feed(data[:3])), name
    (whole,) = stream.feed(data[3:])
    assert wire.parse_berex(whole, combined=combined) == replies


def test_framing():
    stream = Stream()
    assert not list(stream.feed(b"<CP L5"))
    assert list(stream.feed(b"0>x<RRLCM>")) == ["<CPL50>"]


@pytest.mark.parametrize(
    ("frame", "reply"),
    [
        # The app shows every letter it does not know as the resting value.
        ("<RRRFN>", ("RR", "R", ("finishing", None))),
        ("<RRLZZ>", ("RR", "L", ("busy", None))),
        ("<WCLP>", ("WC", "L", ("finishing", None, None))),
        ("<WBRE>", ("WB", "R", ("idle", None, None))),
        ("<SWLP3>", ("SW", "L", ("finishing", None))),
        ("<INCM>", ("IN", "", (None, False))),
        ("<OSDS>", ("OS", "", False)),
        ("<BSCDS>", ("BS", "C", "off")),
        ("<LTRD>", ("LT", "R", False)),
        ("<CPL00>", ("CP", "L", (None, False, None))),
        ("<DSL000000000000>", ("DS", "", None)),
        ("<ARS01>", ("AR", "", "S")),
        ("<ARE01>", ("AR", "", "E")),
        ("<ARL0110630>", ("AR", "", None)),
        ("<DGLS261201>", ("DG", "L", "<DGLS>")),
        ("<DGRE261201>", ("DG", "R", "<DGRE>")),
    ],
)
def test_other_values(frame, reply):
    assert wire.parse_berex(frame, combined=False) == (wire.Reply(*reply),)


@pytest.mark.parametrize("frame", ["<>", "<CP>", "<CPL5>", "<CPX50>", "<CZ123>", "<PRL010>", "<SFL>"])
def test_damaged_replies(frame):
    try:
        assert wire.parse_berex(frame, combined=False) == ()
    except ValueError:
        pass


@pytest.mark.parametrize(("name", "code", "advertised", "model"), v.IDS)
def test_product_ids(name, code, advertised, model):
    assert berex.identify(code, advertised) == model
    found = smartlife.registration(f" {code}\n", advertised, "berex")
    assert (found.key if found else None) == model
    # Another app never accepts the choice.
    assert found is None or found.variant == "berex"


@pytest.mark.parametrize(
    ("kind", "size", "model"),
    [
        ("C", "S", "standard_single"),
        ("A", "K", "standard_double"),
        ("B", "S", "deluxe_single"),
        ("B", "Q", "deluxe_double"),
        ("D", "S", "deluxe_plus_single"),
        ("D", "Q", "deluxe_plus_double"),
    ],
)
def test_every_model(kind, size, model):
    code = f"COW1{kind}{size}234567812345"
    name = f"COWAY-{kind}{size}12345"
    assert berex.identify(code, name) == f"berex_{model}"
    # Case and every character count, and a shorter ID names no mattress.
    for wrong in (code[:-1], code.lower(), "", code[:-1] + "6"):
        assert berex.identify(wrong, name) is None
    assert berex.identify(code, None) is None
    assert berex.identify(code[:17], "COWAY-") is None
