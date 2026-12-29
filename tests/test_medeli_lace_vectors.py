"""Independent iPhone transmit and receive fixtures for both app routes."""

import json
from datetime import datetime, time
from pathlib import Path

import pytest

from custom_components.adjustable_bed.codec import leisi
from custom_components.adjustable_bed.codec import medeli_lace as codec
from custom_components.adjustable_bed.codec.medeli_lace import Group
from custom_components.adjustable_bed.profiles import medeli_lace as app

_FIXTURES = Path(__file__).parent / "fixtures" / "medeli_lace"
MEDELI = json.loads((_FIXTURES / "medeli.json").read_text())
LACE = json.loads((_FIXTURES / "lacesmartbed.json").read_text())


def tx_vectors(data):
    return {row["id"]: row for row in data["test_vectors"]}


def key_frames(data):
    return {
        row["inputs"]["payload"][0]: bytes.fromhex(row["expected_bytes"])
        for row in data["test_vectors"]
        if row["inputs"].get("opcode", row["inputs"].get("group")) == Group.KEY
    }


@pytest.mark.parametrize(
    "vector", MEDELI["test_vectors"] + LACE["test_vectors"], ids=lambda row: row["id"]
)
def test_transmit(vector):
    inputs = vector["inputs"]
    group = Group(inputs.get("group", inputs.get("opcode")))
    if group == Group.CLOCK:
        local = (
            datetime.fromisoformat(inputs["local_time"])
            if "local_time" in inputs
            else datetime(*inputs["local_datetime"])
        )
        result = codec.clock(local)
    else:
        payload = inputs["payload"]
        if group == Group.KEY:
            result = codec.key(payload[0])
        elif group in (Group.WAKE, Group.SLEEP):
            result = codec.schedule(group, bool(payload[0]), time(*payload[1:]))
        elif group == Group.ANTI_SNORE:
            result = codec.anti_snore(
                bool(payload[0]), time(*payload[1:3]), time(*payload[3:5]), payload[5]
            )
        else:
            result = codec.query(group)
    assert result == bytes.fromhex(vector["expected_bytes"])


def test_leisi_uses_a_different_format():
    assert leisi.control(0xA0).hex() == "050aa0af0d"
    assert leisi.control(0xA0) != key_frames(MEDELI)[1] == key_frames(LACE)[1]


def decode(profile, data):
    if (reply := codec.reply(data)) is None:
        return None
    group, payload = reply.group, reply.payload
    medeli = profile is app.MEDELI
    if group == Group.MOTORS and payload:
        return ["motor_count", payload[0]] if medeli else {"motors": payload[0]}
    if group == Group.STATUS:
        if len(payload) < profile.status_minimum:
            return None
        if medeli:
            return ["status", list((payload + bytes(12))[:12])]
        mode, flags, *fields = payload[:12]
        flags_by_name = ("light_on", "wake_on", "timed_sleep_on", "anti_snore_on", "leg_massage_on")
        return {
            "mode": mode,
            **{key: bool(flags & (1 << index)) for index, key in enumerate(flags_by_name)},
            "wake": fields[:2],
            "sleep": fields[2:4],
            "anti_snore": fields[4:8],
            "sensitivity": fields[8],
            "leg_massage_level": fields[9],
        }
    if group == Group.VERSION and len(payload) >= 2:
        version = f"{payload[0]}.{payload[1]}"
        return ["firmware", version] if medeli else {"firmware": version}
    if group in codec.SCHEDULES:
        return ["schedule_ack", group] if medeli else {"settings_ack": group}
    if group == Group.SNORE_HISTORY:
        if len(payload) < profile.snore_minimum:
            return None
        hours = codec.snore_minutes(payload)
        return (
            ["snore_minutes", list(map(len, hours))]
            if medeli
            else {"snore_minutes": list(map(list, hours))}
        )
    if payload:
        return ["key_echo", payload[0]] if medeli else {"command_echo": payload[0]}
    return None


@pytest.mark.parametrize(
    ("profile", "vector"),
    [(app.MEDELI, row) for row in MEDELI["notification_vectors"]]
    + [(app.LACE, row) for row in LACE["receive_vectors"]],
    ids=lambda value: value["id"] if isinstance(value, dict) else value.label,
)
def test_receive(profile, vector):
    buffer = profile.buffer()
    chunks = [
        [
            result
            for frame in buffer.push(bytes.fromhex(chunk))
            if (result := decode(profile, frame.data)) is not None
        ]
        for chunk in vector["chunks"]
    ]
    assert [reply for batch in chunks for reply in batch] == vector["expected"]
    if "expected_by_chunk" in vector:
        assert chunks == vector["expected_by_chunk"]


@pytest.mark.parametrize("profile", [app.MEDELI, app.LACE])
def test_frame_origin_survives_fragment_and_leading_noise(profile):
    stale, fresh = (
        bytes.fromhex(frame)
        for frame in (
            "585a00100200000300040001000103d0",
            "585a00100200000300040001000102cf",
        )
    )
    buffer = profile.buffer()
    assert not buffer.push(b"\xff\x00" + stale[:-1])
    buffer.mark_submission()
    assert buffer.push(stale[-1:] + fresh) == [
        codec.ReceivedFrame(stale, True),
        codec.ReceivedFrame(fresh, False),
    ]


@pytest.mark.parametrize("vector", MEDELI["snore_bitmap_vectors"], ids=lambda row: row["id"])
def test_snore_bitmap(vector):
    assert (
        list(map(list, codec.snore_minutes(bytes.fromhex(vector["payload"]))))
        == vector["expected_minutes"]
    )


def test_snore_bitmap_ignores_the_first_byte_of_each_record():
    first = bytes.fromhex("00 81 01 00 00 00 00 00 08 ff 02")
    second = bytes.fromhex("ff 81 01 00 00 00 00 00 08 00 02")
    assert codec.snore_minutes(first)[:2] == codec.snore_minutes(second)[:2] == ((0, 7, 8, 59), (1,))
