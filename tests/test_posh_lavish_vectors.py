"""A177 Posh+ Lavish 2.8.4 corrected literal and parser comparisons."""

import json
from pathlib import Path

import pytest

from custom_components.adjustable_bed.beds.richmat_mh import protocol
from custom_components.adjustable_bed.codec import richmat

FROZEN = json.loads(
    (Path(__file__).parent / "fixtures" / "posh_lavish_vectors.json").read_text()
)


@pytest.mark.parametrize("row", FROZEN["tests"], ids=lambda row: row["id"])
def test_posh_lavish_accepted_vectors_use_richmat_mh(row):
    data = row["inputs"]
    expected = row["expected_bytes"]
    match data["kind"]:
        case "basic":
            actual = protocol.control_frame(data["opcode"], data["mode"]).hex(" ")
        case "frame":
            actual = richmat.frame(*bytes.fromhex(data["body"])).hex(" ")
        case "rgb":
            actual = protocol.rgb_frame(*data["rgb"]).hex(" ")
        case "checksum_rx":
            actual = str(protocol.chk_sum(data["packet"].replace(" ", ""))).lower()
        case "version_rx":
            events = protocol.Classifier("revive").feed(bytes.fromhex(data["packet"]))
            actual = next((event.data for event in events if event.kind == "version"), "unchanged")
        case "angle_rx":
            event, = protocol.Classifier("revive").feed(bytes.fromhex(data["packet"]))
            actual = f"{event.data}:{event.extra[0]}"
        case "long_worker_direct":
            # This dormant generic worker can forward a caller template with its
            # placeholder intact. The signed wizard's saves use the ONCE encoder.
            literal = bytes.fromhex(expected)
            assert not richmat.is_valid(literal)
            assert literal[:-1] == protocol.control_frame(data["opcode"], data["mode"])[:-1]
            return
        case other:
            pytest.fail(f"Unknown frozen vector kind: {other}")
    assert actual == expected


def test_posh_lavish_corrected_followup_frames():
    assert protocol.TX_MATTRESS.hex() == "5e1a000179"
    assert [frame.hex() for frame in protocol.alarm_frames(300, 0x2E)] == [
        "6e052c009f", "6e06012ea3",
    ]
    assert protocol.light_timer_frame(65).hex() == "6e0b0041ba"
    assert protocol.control_frame(0x25).hex() == "6e01002594"
    assert protocol.control_frame(0x26).hex() == "6e01002695"
    assert protocol.control_frame(0x31).hex() == "6e010031a0"


def test_every_named_posh_lavish_catalogue_literal_matches_codec():
    for model, commands in FROZEN["catalog"].items():
        for key, hex_frame in commands:
            frame = bytes.fromhex(hex_frame)
            assert protocol.control_frame(frame[3]) == frame, (model, key)
