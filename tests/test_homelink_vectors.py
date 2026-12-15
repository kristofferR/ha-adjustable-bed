"""Literal manufacturer values from HomeLink 22.8."""

import pytest

from custom_components.adjustable_bed.codec.homelink import (
    Heartbeat,
    Pending,
    Receiver,
    Sender,
    State,
    angles,
    family_key,
    readings,
)
from custom_components.adjustable_bed.profiles import homelink as app
from tests.homelink_vectors import CONTROLS, STATES


@pytest.mark.parametrize("vector,action,address,key,previous,count,expected", CONTROLS)
def test_controls(
    vector: str, action: str, address: int, key: str, previous: int, count: int, expected: str
) -> None:
    sender = Sender(previous, count)
    secret = bytes.fromhex(key)
    if action in ("Poll", "Setup query"):
        value = sender.query(address, secret, setup=action == "Setup query")
    else:
        command = {
            **app.DIRECTIONS,
            **{name: angles(*pair) for name, pair in app.PRESETS.items()},
            "scene": angles(15, 40),
            "stop": app.STOP,
        }[action.lower().replace(" ", "_").replace("foot", "legs")]
        value = sender.control(address, secret, command)
    assert value.hex() == expected, vector


KEY = bytes.fromhex("10203040")
PENDING = bytes.fromhex("4d167bc4010203040506b8afdeadc0de")
BEAT = bytes.fromhex("6e163bca143137411225481624320452")


def test_setup_and_batch() -> None:
    assert family_key("SAMPLE-12345", legacy=True).hex() == "17912217"
    assert family_key("SAMPLE-12345", legacy=False).hex() == "0479c5ef"
    assert family_key("A", legacy=True).hex() == "11111111"
    assert (
        Sender(40, 8).query(17, KEY, setup=False, others=(24, 25)).hex()
        == "461c67b4eb564353e8fa99a9158b2bdc41e3e475588fb939"
    )
    pending = Pending(bytes.fromhex("010203040506"), 44984, bytes.fromhex("deadc0de"))
    assert Receiver().parse(PENDING) == pending
    assert Receiver().parse(b"\xa5\x5a" + PENDING + bytes.fromhex("050000000000")) == pending
    assert (
        Sender(40, 8).register(17, KEY, pending).hex()
        == "6db64368931d2d2c7d9047a7e711e057a07c3ad898513683"
    )
    with pytest.raises(ValueError):
        Sender(40, 8).register(273, KEY, pending)
    assert Sender(40, 8).discover().hex() == "6db64368931d0d2c5c56c63e5f0f65ca0a67aa63130b1ed8"
    assert Sender(255, 8).discover().hex() == "6db64368931d0d045c7ec63e5f0f65ca0a67aa63130b7d5c"
    assert Receiver().parse(BEAT, KEY) == Heartbeat(17, 7, "1.2.4660.305419896.5")
    receiver = Receiver()
    assert receiver.parse(BEAT[:-1] + b"\0", KEY) is None
    assert receiver.parse(BEAT, KEY) == Heartbeat(17, 7, "1.2.4660.305419896.5")
    assert receiver.parse(PENDING) is None
    assert Receiver().parse(
        bytes.fromhex("6db64368931d4c25e367992863991fdd07b3ee775c8c1ea3"), KEY
    ) == State(17, 0, bytes.fromhex("12340146500a02"))


@pytest.mark.parametrize("value,address,group,data", STATES)
def test_feedback(value: str, address: int, group: int, data: str) -> None:
    receiver = Receiver()
    frame = bytes.fromhex(value)
    assert receiver.parse(frame, KEY) == State(address, group, bytes.fromhex(data))
    assert receiver.parse(frame, KEY) is None
    assert receiver.parse(frame[:-1] + bytes([frame[-1] ^ 1]), KEY) is None
    assert readings(bytes.fromhex(data)) is not None
    assert readings(bytes.fromhex(data)[:13]) is None
