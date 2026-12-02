"""Frozen SHUS 1.0.1 (6) synthetic vectors from the signed app evidence."""

import json
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

import pytest

from custom_components.adjustable_bed.codec import shus

_VECTORS = json.loads((Path(__file__).parent / "fixtures/shus/vectors.json").read_text())


def _decode(record: shus.Notification) -> dict[str, object]:
    if isinstance(record, shus.Body):
        return {
            "heat": record.heat,
            "pressure_set": list(record.firmness.setpoints),
            "pressure_saved": list(record.firmness.saved),
            "pressure_current": list(record.firmness.current),
        }
    if isinstance(record, shus.Waist):
        return {
            "waist_set": list(record.firmness.setpoints),
            "waist_saved": list(record.firmness.saved),
            "waist_current": list(record.firmness.current),
        }
    if isinstance(record, shus.Settings):
        return {
            "positions": list(record.positions),
            "mode": record.mode,
            "inflation": list(asdict(record.inflation).values()),
            "lift_time": record.lift_time,
            "alarm": list(asdict(record.awakening).values()),
        }
    return {"opcode": record.opcode, "status": record.value}


@pytest.mark.parametrize("vector", _VECTORS, ids=lambda vector: vector["id"])
def test_frozen_shus_vector(vector):
    spec = vector["inputs"]
    builder = spec["builder"]
    expected = bytes.fromhex(vector["expected_bytes"])
    if builder == "receive":
        chunks = [bytes.fromhex(chunk) for chunk in spec["chunks"]]
        assert b"".join(chunks) == expected
        stream = shus.Stream()
        assert [_decode(item) for chunk in chunks for item in stream.feed(chunk)] == (
            vector["expected_decode"]
        )
        return

    args = spec.get("args", [])
    match builder:
        case "motors":
            actual = shus.motor_vector(*args)
        case "motor_cleanup":
            values = [progress // 5 for progress in spec["cached_progress"]]
            left, foot = values[:2]
            right = values[2] if spec["layout"] == "split" else left
            actual = shus.motor_vector(left, foot, right, foot)
        case "heat":
            actual = shus.heat(*args)
        case "pressure":
            actual = shus.firmness(*args)
        case "voice_firmness":
            held, target = spec["opposite_set_byte"] & 255, spec["preset"]
            if spec["selected_side"] == "left":
                actual = shus.firmness(target, held)
            else:
                actual = shus.firmness(held, target)
        case "section_pressure":
            actual = shus.sections(*args)
        case "mode":
            actual = shus.mode(shus.Mode(*args))
        case "heartbeat":
            actual = shus.heartbeat()
        case "clock":
            actual = shus.clock(datetime(2000 + args[0], *args[1:]))
        case "schedule":
            actual = shus.schedule(shus.ScheduleKind(args[0]), *args[1:])
        case _:
            pytest.fail(f"Unexpected SHUS fixture builder {builder}")
    assert actual == expected


def test_stream_bounds_and_signed_values():
    stream = shus.Stream()
    assert stream.feed(bytes.fromhex("00 bb 00 bb 03 31 bb 06 31 05 01 02")) == []
    assert stream.feed(bytes.fromhex("bb 05 99 ff bb bb 12 31 01 00 8b 37")) == []
    assert stream.feed(bytes.fromhex("00 00 98 25 00 00 00 00 00 00 07")) == [
        shus.Body(0, shus.Firmness((139, 55), (0, 0), (-104, 37))),
    ]
    assert stream.feed(bytes.fromhex("bb 05 28 ff 00")) == [shus.Status(0x28, -1)]
