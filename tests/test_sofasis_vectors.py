"""The Sofasis codec writes and reads both apps' frozen literals byte for byte."""

import json

import pytest

from custom_components.adjustable_bed.codec import sofasis as codec
from custom_components.adjustable_bed.codec.json_record import compact_json
from tests import sofasis_vectors as frozen


@pytest.mark.parametrize(
    ("action", "build", "arguments", "expected"), [*frozen.HOME, *frozen.BLUETOOTH],
    ids=[f"{app}:{row[0]}" for app, rows in (("home", frozen.HOME), ("bluetooth", frozen.BLUETOOTH)) for row in rows],
)
def test_every_frame(action, build, arguments, expected):
    assert getattr(codec, build)(*arguments) == expected
    # The carrier is the shared compact JSON record.
    assert compact_json(json.loads(expected)) == expected


@pytest.mark.parametrize("size", [1, 20, 100, 1000])
def test_a_list_arrives_in_pieces(size):
    reader = codec.UnitList()
    data = frozen.UNIT_LIST
    parts = [reader.feed(data[start : start + size]) for start in range(0, len(data), size)]
    assert parts[:-1] == [None] * (len(parts) - 1)
    # Repeated and empty addresses are dropped, and missing fields have a safe value.
    assert parts[-1] == (
        codec.Unit(frozen.MAIN, main=True, online=True, moving=None, senses_current=True, end="REV"),
        codec.Unit(frozen.UNIT, main=False, online=False, moving="FWD", senses_current=False, end=None),
    )


@pytest.mark.parametrize("broken", [b"noise", b'{"x":1}', b'{"devices":3}', b'{"devices":[}', b"[" * 9000, b'{"' + b"a" * 17000])
def test_a_broken_list_does_not_spoil_the_next_one(broken):
    reader = codec.UnitList()
    assert reader.feed(broken) is None
    assert len(reader.feed(frozen.UNIT_LIST) or ()) == 2


def test_a_new_request_drops_half_a_list():
    reader = codec.UnitList()
    assert reader.feed(frozen.UNIT_LIST[:50]) is None
    reader.reset()
    assert len(reader.feed(frozen.UNIT_LIST) or ()) == 2


def test_status_events():
    def status(event, mac, **fields) -> codec.Status:
        names = ("status", "relay", "online", "busy", "reason", "end", "run_ms")
        return codec.Status(event, mac, **{name: fields.get(name) for name in names})

    assert codec.parse_status(frozen.ACCEPTED) == status("ACK", frozen.MAIN, status="ACCEPTED", relay="FWD")
    assert codec.parse_status(frozen.BUSY) == status(
        "ACK", frozen.MAIN, status="REJECTED_BUSY", busy="HANDSET"
    )
    assert codec.parse_status(frozen.DONE) == status(
        "MOTOR_DONE", frozen.UNIT, relay="IDLE", reason="END_REACHED", end="FWD", run_ms=7350
    )
    assert codec.parse_status(frozen.OFFLINE) == status("STATE", frozen.UNIT, online=False)
    # A field of another type is missing, never converted.
    assert codec.parse_status(b'{"ev":"ACK","mac":7,"relay":["FWD"],"online":1,"run":true}') == status("ACK", "")
    for broken in (b"", b"{", b"[]", b"\xff"):
        assert codec.parse_status(broken) is None


def test_information_record():
    assert codec.parse_info(frozen.INFO) == codec.Info("1.2.0 (build 34)", frozen.MAIN)
    assert codec.parse_info(b'{"fw":"1.2.0"}') == codec.Info("1.2.0", None)
    assert codec.parse_info(b"old") == codec.Info(None, None)
