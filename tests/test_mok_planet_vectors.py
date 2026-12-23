"""The Mok Planet codec reproduces every frame its app's bed controls send, byte for byte."""

import zlib

import pytest

from custom_components.adjustable_bed.codec import mok_planet as codec
from custom_components.adjustable_bed.profiles import mok_planet as app
from tests.mok_planet_vectors import STATE_REPLY, VECTORS

REQUESTS = {
    **{key: codec.movement(place, up=up) for key, (place, up) in app.MOVEMENTS.items()},
    **{key: codec.mode(number) for key, number in app.MODES.items()},
    "back release": codec.stop(codec.BACK), "back release 2": codec.stop(codec.BACK),
    "legs release": codec.stop(codec.LEGS), "legs release 2": codec.stop(codec.LEGS),
    "stop after a mode": codec.stop(codec.EVERYTHING), "stop after legs": codec.stop(codec.LEGS),
    "demo start": codec.anti_snore_demo(True), "demo stop": codec.anti_snore_demo(False),
    "demo close": codec.anti_snore_demo(False),
}


def test_every_control_has_a_frame():
    assert REQUESTS.keys() == VECTORS.keys()


@pytest.mark.parametrize("name", VECTORS)
def test_every_frame(name):
    sequence, expected = VECTORS[name]
    frame = REQUESTS[name].frame(sequence)
    assert frame.hex() == expected
    assert [len(piece) for piece in codec.pieces(frame)] == [20, len(frame) - 20]
    assert b"".join(codec.pieces(frame)) == frame


@pytest.mark.parametrize(("name", "wait"), [("back_up", 555), ("demo start", 550)])
def test_the_wait_for_a_reply_depends_on_the_length(name, wait):
    assert codec.reply_wait_ms(bytes.fromhex(VECTORS[name][1])) == wait


def _frame(kind: int, content: bytes, *, sequence: int = 5) -> bytes:
    head = bytes((1, 1, 0, 0, 0, 0, kind, 0, 1, 0, 0, 0, sequence, 0x25, 0)) + content
    return head + zlib.crc32(head).to_bytes(4) + bytes.fromhex("245f402d")


def test_replies_are_joined_and_checked():
    receiver = codec.Receiver()
    reply = bytes.fromhex(STATE_REPLY)
    assert receiver.feed(reply[:20]) == []
    assert receiver.feed(reply[20:]) == [codec.Reply(27, 0x2505, 0)]
    # A state sent unasked, a request, a wrong checksum and noise are not replies.
    broken = bytearray(_frame(3, b"\0\0"))
    broken[12] ^= 1
    noise = [_frame(1, bytes(12)), _frame(2, b""), bytes(broken), b"\0$_@-", b"$_@-"]
    assert receiver.feed(b"".join(noise)) == []
    # Two frames in one notification, one of them an acknowledgement without a status.
    assert receiver.feed(_frame(3, b"\0\2") + _frame(0, b"", sequence=6)) == [
        codec.Reply(5, 0x2500, 2), codec.Reply(6, 0x2500, None),
    ]
