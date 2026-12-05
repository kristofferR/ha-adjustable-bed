"""Frozen Luna 1.0.12 write and notification vectors, across all seven routes."""

import json
from pathlib import Path

import pytest

from custom_components.adjustable_bed.codec import (
    aidi,
    jinyatu,
    langjue,
    sino,
    stareep_mi,
    xiaomeng,
)

_VECTORS = json.loads(Path(__file__).with_name("fixtures").joinpath("luna_vectors.json").read_text())

_AIDI_KEYS = (
    "head_up", "head_down", "back_up", "back_down", "legs_up", "legs_down",
    "lumbar_up", "lumbar_down", "stop", "flat", "movie", "zero_g", "anti_snore",
    "sleep_aid", "yoga", "save_1", "memory_1", "save_2", "memory_2", "heartbeat",
)


@pytest.mark.parametrize("vector", _VECTORS, ids=[row["id"] for row in _VECTORS])
def test_frozen_luna_frames(vector):
    args = vector["inputs"]["arguments"]
    literal = bytes.fromhex(vector["expected_bytes"])
    decoded = vector.get("decoded")
    match vector["inputs"]["kind"]:
        case "literal":
            frame = aidi.fixed(_AIDI_KEYS[int(vector["id"].rsplit("-", 1)[1]) - 1])
        case "aidi":
            frame = aidi.angle_frame(args[0], bytes(args[1]))
            if decoded is not None:
                assert aidi.angles(frame) == tuple(decoded)
        case "jinyatu":
            frame = jinyatu.frame(*args)
            if decoded is not None:
                replies = jinyatu.Replies()
                assert replies.feed(frame[:4]) == ()
                assert replies.feed(frame[4:]) == (bytes(decoded),)
        case "okin":
            op, payload = args
            if op in (2, 4):
                frame = langjue.preset(payload[0], save=op == 4)
            elif op == 1:
                frame = langjue.payload_motion(payload[0], bytes(payload[1:]))
            else:
                frame = langjue.payload_frame(langjue.Op(op), bytes(payload))
            if decoded is not None:
                replies = langjue.PayloadNotifications()
                assert replies.feed(frame[:4]) == ()
                assert replies.feed(frame[4:]) == (langjue.Notification(langjue.Op(op), bytes(decoded)),)
        case "meimeng":
            frame = stareep_mi.mattress_frame(*(bytes(tlv) for tlv in args[0]))
        case "meimeng_notification":
            replies = stareep_mi.Notifications(mattress=True)
            assert replies.feed(literal[:7]) == ()
            assert replies.feed(literal[7:]) == (tuple((row[0], bytes(row[1:])) for row in args[1]),)
            return
        case "ascii":
            command = args[0]
            if command == "get_mac=?":
                frame = xiaomeng.IDENTITY_QUERY
            else:
                key, separator, edge = command.removeprefix("setkey=").partition(",")
                frame = xiaomeng.key_frame(int(key, 16), pressed=edge == "01" if separator else None)
        case "json":
            frame = sino.frame(args[0], [tuple(item) for item in args[1]])
        case "json_notice":
            replies = sino.Replies()
            assert replies.feed(literal[:20], 1.0) == ()
            assert replies.feed(literal[20:], 1.1) == tuple(sino.Reply(*row, args[0]) for row in decoded)
            return
        case "sino_advertisement":
            assert literal[2:6].hex() == args[2]
            return
        case other:
            pytest.fail(f"Unexpected frozen vector kind: {other}")
    assert frame == literal
