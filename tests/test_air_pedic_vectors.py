"""Air-Pedic Adjustable Air Bed 1.2.238 wire examples."""

from custom_components.adjustable_bed.codec import air_pedic as wire
from custom_components.adjustable_bed.codec.personal_comfort import Side
from custom_components.adjustable_bed.profiles.air_pedic import PROFILES, base_frame
from tests.air_pedic_vectors import P1, P2, P3, P4

_ACTIONS = {
    201: "head_up",
    202: "head_down",
    203: "head_stop",
    204: "feet_up",
    205: "feet_down",
    206: "feet_stop",
    207: "lumbar_up",
    208: "lumbar_down",
    209: "lumbar_stop",
    210: "head_up",
    211: "head_down",
    230: "zero_g",
    231: "anti_snore",
    233: "flat",
    252: "massage_head",
    253: "massage_foot",
    254: "massage_off",
    261: "light_toggle",
    262: "resume_2",
    263: "resume_1",
    **{219 + i: f"memory_{i}" for i in range(1, 5)},
    **{239 + i: f"save_{i}" for i in range(1, 5)},
    **{254 + i: f"full_{i}" for i in range(1, 5)},
}


def test_anm_vectors():
    ops = {101: wire.PRESSURE, 102: wire.RESERVE, 103: wire.PORTS, 104: wire.STOP}
    for ports, code, key, ends, middle, delta, uuid, expected in P1:
        side: Side = "right" if key == 2 else "left"
        if code in ops:
            actual = wire.anm(ports, ops[code], side)
        else:
            actual = wire.anm_target(
                ports, side, wire.Pressure(middle, ends), wire.Pressure(middle - delta, ends)
            )
        assert (wire.ANM_WRITE, actual.hex()) == (uuid, expected)


def test_ras_vectors():
    for code, key, ends, middle, uuid, expected in P2:
        side: Side = "right" if key == 2 else "left"
        if code == 102:
            actual = wire.ras_target(side, wire.Pressure(middle, ends))
        elif code == 104:
            actual = wire.ras_stop()
        else:
            actual = wire.ras_read(side if code == 101 else None), b""
        assert actual == (uuid, bytes.fromhex(expected))


def test_base_vectors():
    for code, level, uuid, expected in P3:
        assert base_frame(PROFILES["reverie"], _ACTIONS[code], level) == (
            uuid,
            bytes.fromhex(expected),
        )
    for code, level, passes, uuid, expected in P4:
        action = _ACTIONS[code] if code != 261 else ("light_on" if level else "light_off")
        actual = base_frame(PROFILES["rev_lumbar"], action, level)
        if passes == 2:
            # The phone can scale the same mutable argument twice. A second base
            # must receive the intended level even when the app would overflow.
            assert (actual[0], (actual[1][0] * 10) & 255) == (uuid, int(expected, 16))
            assert (
                base_frame(PROFILES["rev"], action, level) == actual == (uuid, bytes([level * 10]))
            )
        else:
            assert actual == (uuid, bytes.fromhex(expected))


def test_anm_stream_boundaries_and_nonvalidating_receive_sum():
    frame = bytes.fromhex("55 04 83 12 13 20 21 03 00 aa")
    buffer = bytearray()
    assert not list(wire.packets(buffer, b"junk" + frame))
    assert not list(wire.packets(buffer, frame[:3]))
    assert list(wire.packets(buffer, frame[3:] + frame[:-1] + b"X" + frame)) == [frame, frame]
    assert wire.pressure(frame, "left", 4) == wire.Pressure(32, 33)
    assert wire.pressure(frame, "right", 4) == wire.Pressure(18, 19)
