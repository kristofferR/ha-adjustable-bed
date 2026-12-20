"""Profile and response boundaries from the mattress app."""

import pytest

from custom_components.adjustable_bed.codec import aireloom_adapt as wire
from custom_components.adjustable_bed.profiles import aireloom_adapt as app
from tests import aireloom_adapt_vectors as v


def test_serial_and_clock():
    assert (wire.CONFIG.hex(), wire.ERASE.hex(), wire.DOWNLOAD.hex()) == (v.CONFIG, v.ERASE, "ff00")
    assert {key: frame.hex() for key, frame in wire.STOPS.items()} == v.STOPS
    for epoch, frame in v.CLOCKS:
        assert app.clock_frame(epoch).hex() == frame
    for side, weight, height, frame in v.CALIBRATION:
        assert wire.calibration(side, weight, height).hex() == frame
    assert wire.clock_reply(b"\xff\xf1") == (False, None)
    assert wire.clock_reply(b"\x0f\x0f\0\1\2") == (True, 513)
    for short in (b"", b"\xff"):
        with pytest.raises(ValueError):
            wire.clock_reply(short)


@pytest.mark.parametrize(("source", "side", "weight", "height", "inches", "frame"), v.INPUTS)
def test_calibration(source, side, weight, height, inches, frame):
    metrics = app.metrics(source, height == 5, weight, height, inches)
    assert metrics and wire.calibration(side, *metrics).hex() == frame


@pytest.mark.parametrize(("layout", "side", "source", "digits", "frame"), v.PROFILES)
def test_profiles(layout, side, source, digits, frame):
    assert (
        app.profile_frame(app.LAYOUTS[layout].mode, app.levels(source, digits, side)).hex() == frame
    )


def test_thresholds():
    targets = wire.direct(bytes.fromhex("fa001628507f" * 2))
    sample = wire.status(bytes.fromhex("00040e31777800050f327679") + bytes(8))
    for key, layout in app.LAYOUTS.items():
        assert app.profile_frame(15, layout.correction(targets, sample)).hex() == v.CORRECTIONS[key]
        assert app.profile_frame(15, layout.test_values(True)).hex() == (
            v.HIGH_SINGLE if key == "5" else v.HIGH
        )
        assert app.profile_frame(15, layout.test_values(False)).hex() == (
            v.LOW_SINGLE if key == "5" else v.LOW
        )
    assert (
        app.profile_frame(15, app.LAYOUTS["4"].test_values(False, (4, 5, 14, 8, 9, 15) * 2)).hex()
        == v.MASK
    )
    assert not any(
        app.LAYOUTS["4"].correction(wire.direct(bytes([138]) * 12), wire.status(bytes([10]) * 20))
    )
    assert not app.metrics("saved", False, 0, 1, None)
    assert not app.metrics("manual", True, 180, 5, None)
    assert app.eligible("2.0.09") and app.eligible("6.3.00")
    assert not app.eligible("2.0.10") and not app.eligible("6.2.99")
    assert wire.revision(bytes.fromhex("1241ff02")) == ("1.2.65", "-1,2")


def test_serial_requires_whole_reply_and_matching_operation():
    for value in (
        "ff0300000201",
        "ff00000002",
        "ff80000002",
        "f10300000201",
        "ff01000002",
        "ff0d000002" + "01" * 12,
    ):
        with pytest.raises(ValueError):
            wire.serial_reply(2, bytes.fromhex(value))
    for value in ("ff09000007" + "00" * 8, "ff0a00000702" + "00" * 8):
        with pytest.raises(ValueError):
            wire.serial_reply(7, bytes.fromhex(value))
    assert wire.serial_reply(2, b"\0") is None
    assert wire.serial_reply(2, bytes.fromhex("ff0200000101")) is None
    assert wire.serial_reply(1, bytes.fromhex("ff02000001ff")) == {"result": "wrong_mode"}
    assert wire.serial_reply(2, bytes.fromhex("ff0200000200")) == {"result": "erase_failed"}


def test_multipart_reply_and_signed_units():
    reply = wire.ProfileReply()
    for packet in ("fff000008a", "ffe40000ff", "ffe60000007f808abfc0f6ff8190c1fe"):
        assert reply.feed(bytes.fromhex(packet)) is None
    assert [x.value for _, x in reply.progress] == [0, 127, 0, 10, 63, -64, -10, -1, 1, 16, -63, -2]
    assert [x.unit for _, x in reply.progress] == ["mb"] * 2 + ["s"] * 10
    for value in ("ff0100", "ff010000", "ffe20000", "ffe30000", "ffe30000" + "00" * 12, "ffe60000"):
        with pytest.raises(ValueError):
            reply.feed(bytes.fromhex(value))
    missing_flags = wire.ProfileReply()
    assert missing_flags.feed(bytes.fromhex("ffe2000083" + "00" * 11)) is None
    assert missing_flags.feed(bytes.fromhex("ffe30000" + "8a" * 12)) == "errors"
    assert missing_flags.faults() == [["unknown"]] + [[]] * 11
    assert reply.feed(bytes.fromhex("fff5000081")) is None
    assert reply.feed(bytes.fromhex("ffe1000082")) is None
    assert reply.feed(bytes.fromhex("ffe20000" + "83" * 12)) is None
    assert reply.feed(bytes.fromhex("ffe30000" + "8a" * 12)) == "errors"
    assert reply.errors == b"\x83" * 12 and reply.flags == b"\x81" + bytes(11)
    assert reply.sensors == b"\x82" + bytes(12)
    assert reply.values == (wire.Value(10, "s"),) * 12
    assert reply.faults()[0] == ["ambient", "excess_pressure", "regulation"]
    assert wire.cached_profile(bytes.fromhex("ff000000") + bytes(24)) is None
    assert wire.cached_profile(bytes.fromhex("ff000000") + bytes(25)) == (wire.Value(0, "mb"),) * 12


def test_history_pair_completion_and_unsigned_measurements():
    frame = bytes.fromhex("0101020000000000" + "8a" * 12)
    stream = wire.History()
    for _ in range(2):
        with pytest.raises(ValueError):
            stream.feed(frame[:-1])
        assert not stream.feed(frame)
    assert stream.feed(frame)
    session = stream.sessions[0]
    assert session.targets == (wire.Value(10, "s"),) * 12
    assert [m.pressures for m in session.movements[0]] == [(138,) * 12] * 2
    assert not wire.History().feed(bytes.fromhex("01020000") + bytes(16))
    with pytest.raises(ValueError):
        wire.History().feed(bytes.fromhex("01090000") + bytes(16))
