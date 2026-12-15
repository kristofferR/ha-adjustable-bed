"""The four deviceCFG rows, the default decoder and the chamber-specific pump."""

from dataclasses import replace

from custom_components.adjustable_bed.codec import myisense as wire
from custom_components.adjustable_bed.profiles.myisense import STATUS_LAYOUTS
from tests.myisense_vectors import PRESSURES, STATUS, STOPS

EXPECTED = wire.Status(22136, 39612, 6, 2, 15356416, False)


def test_base_receivers() -> None:
    for encoded, light in STATUS:
        assert wire.parse_status(bytes.fromhex(encoded), STATUS_LAYOUTS) == (
            "secondary" if light is None else replace(EXPECTED, light=light)
        )
    assert EXPECTED.seconds == 600
    assert replace(EXPECTED, timer=-1).seconds == 0
    flagged = bytes.fromhex(STATUS[1][0])
    assert wire.parse_status(flagged, ()) == replace(EXPECTED, light=True)
    assert wire.parse_status(flagged[:17], STATUS_LAYOUTS) == replace(EXPECTED, light=True)
    for length in range(15):
        assert wire.parse_status(flagged[:length], STATUS_LAYOUTS) is None
    for size in (15, 16, 17, 19, 20, 23):
        for value in range(256):
            data = (bytes(14) + bytes([value])).ljust(size, b"\xff")
            assert wire.parse_status(data, STATUS_LAYOUTS) == (
                "secondary"
                if size in (19, 23) and value & 32
                else wire.Status(0, 0, 0, 0, 0, bool(value))
            )


def test_chamber_writes_and_signed_responses() -> None:
    for side, uuid, pressure, expected in PRESSURES:
        assert (wire.WRITE[side], wire.pressure(pressure).hex()) == (uuid, expected)
    for uuid, disconnect, expected in STOPS:
        assert (wire.PUMP_STOP, wire.stop(disconnect=disconnect).hex()) == (uuid, expected)
    assert wire.firmness(b"\xff\x37\x01\x80") == 55
    assert wire.firmness(b"\xff") == 0
    assert wire.pump_status(b"\x00\x01") == 256
    assert wire.pump_status(b"\xff\x01") == -1
    assert wire.pump_status(b"\x01\xff") == -255
    assert wire.pump_status(b"\x00") is None
