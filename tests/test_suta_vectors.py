"""Accepted P1/P2 final frames and original P2 constructor literals."""

import json

import pytest

from custom_components.adjustable_bed.codec import suta as codec
from tests.suta_vectors import BINARY_LITERALS, ROOT, VECTORS


@pytest.mark.parametrize("vector", VECTORS, ids=lambda v: v["id"])
def test_final_frames(vector):
    inputs = vector["inputs"]
    packet = codec.text(inputs["command"]) if vector["protocol"] == "P1" else codec.from_prefix(bytes.fromhex(inputs["prefix"]))
    assert packet.hex() == vector["expected_bytes"]


@pytest.mark.parametrize("vector", BINARY_LITERALS, ids=lambda v: v["label"])
def test_constructor_literals(vector):
    assert codec.from_prefix(bytes.fromhex(vector["prefix"])).hex() == vector["final_bytes"]


@pytest.mark.parametrize(
    "vector", json.loads((ROOT / "vectors_32337.json").read_text()), ids=lambda v: v["id"],
)
def test_current_app_frames(vector):
    inputs = vector["inputs"]
    if "prefix" in inputs:
        frame = codec.from_prefix(bytes.fromhex(inputs["prefix"]))
    elif "alarm_op" in inputs:
        frame = codec.text(codec.alarm_command(
            inputs["alarm_op"], inputs["weekday"], inputs["hhmm"], inputs["loop"],
        ))
    elif "timer" in inputs:
        frame = codec.text(f"AT+FUN={inputs['axis']}TIME " + codec.fan_timer(int(inputs["timer"])))
    else:
        frame = codec.text(inputs["command"])
    assert frame.hex() == vector["expected_bytes"]
