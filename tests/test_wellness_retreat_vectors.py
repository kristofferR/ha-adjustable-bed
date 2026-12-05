"""Play back the Wellness Retreat 1.0.5 frozen frames without BLE."""

from collections.abc import Callable

import pytest

from custom_components.adjustable_bed.codec import sleep_assistant as codec
from custom_components.adjustable_bed.profiles import wellness_retreat as app

_SIDES = {"BOTH": 0, "A": 1, "B": 2}


def _alarm(slot: int, hour: int, minute: int, days: list[int], enabled: bool) -> bytes:
    return codec.alarm(slot, hour, minute, "2", sum(1 << ((day + 1) % 7) for day in days), enabled)


def _remote(key: int, side: str) -> bytes:
    return app.frame(key, _SIDES[side])


@pytest.mark.parametrize(("builder", "args", "expected"), (
    pytest.param(_remote, (1, 'BOTH'), "aa03000b0004010100000000f9f355", id="head_up-BOTH"),
    pytest.param(_remote, (1, 'A'), "aa03000b0004010100000001f8f355", id="head_up-A"),
    pytest.param(_remote, (1, 'B'), "aa03000b0004010100000002f7f355", id="head_up-B"),
    pytest.param(_remote, (2, 'BOTH'), "aa03000b0004010200000000f8f355", id="head_down-BOTH"),
    pytest.param(_remote, (2, 'A'), "aa03000b0004010200000001f7f355", id="head_down-A"),
    pytest.param(_remote, (2, 'B'), "aa03000b0004010200000002f6f355", id="head_down-B"),
    pytest.param(_remote, (4, 'BOTH'), "aa03000b0004010400000000f6f355", id="foot_up-BOTH"),
    pytest.param(_remote, (4, 'A'), "aa03000b0004010400000001f5f355", id="foot_up-A"),
    pytest.param(_remote, (4, 'B'), "aa03000b0004010400000002f4f355", id="foot_up-B"),
    pytest.param(_remote, (8, 'BOTH'), "aa03000b0004010800000000f2f355", id="foot_down-BOTH"),
    pytest.param(_remote, (8, 'A'), "aa03000b0004010800000001f1f355", id="foot_down-A"),
    pytest.param(_remote, (8, 'B'), "aa03000b0004010800000002f0f355", id="foot_down-B"),
    pytest.param(_remote, (80, 'BOTH'), "aa03000b0004015000000000aaf355", id="tilt_up-BOTH"),
    pytest.param(_remote, (80, 'A'), "aa03000b0004015000000001a9f355", id="tilt_up-A"),
    pytest.param(_remote, (80, 'B'), "aa03000b0004015000000002a8f355", id="tilt_up-B"),
    pytest.param(_remote, (160, 'BOTH'), "aa03000b000401a0000000005af355", id="tilt_down-BOTH"),
    pytest.param(_remote, (160, 'A'), "aa03000b000401a00000000159f355", id="tilt_down-A"),
    pytest.param(_remote, (160, 'B'), "aa03000b000401a00000000258f355", id="tilt_down-B"),
    pytest.param(_remote, (134217728, 'BOTH'), "aa03000b0004010000000800f2f355", id="flat-BOTH"),
    pytest.param(_remote, (134217728, 'A'), "aa03000b0004010000000801f1f355", id="flat-A"),
    pytest.param(_remote, (134217728, 'B'), "aa03000b0004010000000802f0f355", id="flat-B"),
    pytest.param(_remote, (4096, 'BOTH'), "aa03000b0004010010000000eaf355", id="zero_g-BOTH"),
    pytest.param(_remote, (4096, 'A'), "aa03000b0004010010000001e9f355", id="zero_g-A"),
    pytest.param(_remote, (4096, 'B'), "aa03000b0004010010000002e8f355", id="zero_g-B"),
    pytest.param(_remote, (8192, 'BOTH'), "aa03000b0004010020000800d2f355", id="read_preset-BOTH"),
    pytest.param(_remote, (8192, 'A'), "aa03000b0004010020000801d1f355", id="read_preset-A"),
    pytest.param(_remote, (8192, 'B'), "aa03000b0004010020000802d0f355", id="read_preset-B"),
    pytest.param(_remote, (16384, 'BOTH'), "aa03000b0004010040000800b2f355", id="tv_preset-BOTH"),
    pytest.param(_remote, (16384, 'A'), "aa03000b0004010040000801b1f355", id="tv_preset-A"),
    pytest.param(_remote, (16384, 'B'), "aa03000b0004010040000802b0f355", id="tv_preset-B"),
    pytest.param(_remote, (32768, 'BOTH'), "aa03000b00040100800000007af355", id="anti_snore-BOTH"),
    pytest.param(_remote, (32768, 'A'), "aa03000b000401008000000179f355", id="anti_snore-A"),
    pytest.param(_remote, (32768, 'B'), "aa03000b000401008000000278f355", id="anti_snore-B"),
    pytest.param(_remote, (1073741824, 'BOTH'), "aa03000b0004010000004000baf355", id="demo-BOTH"),
    pytest.param(_remote, (1073741824, 'A'), "aa03000b0004010000004001b9f355", id="demo-A"),
    pytest.param(_remote, (1073741824, 'B'), "aa03000b0004010000004002b8f355", id="demo-B"),
    pytest.param(_remote, (2048, 'BOTH'), "aa03000b0004010008000000f2f355", id="massage_head-BOTH"),
    pytest.param(_remote, (2048, 'A'), "aa03000b0004010008000001f1f355", id="massage_head-A"),
    pytest.param(_remote, (2048, 'B'), "aa03000b0004010008000002f0f355", id="massage_head-B"),
    pytest.param(_remote, (1024, 'BOTH'), "aa03000b0004010004000000f6f355", id="massage_foot-BOTH"),
    pytest.param(_remote, (1024, 'A'), "aa03000b0004010004000001f5f355", id="massage_foot-A"),
    pytest.param(_remote, (1024, 'B'), "aa03000b0004010004000002f4f355", id="massage_foot-B"),
    pytest.param(_remote, (67108864, 'BOTH'), "aa03000b0004010000000400f6f355", id="massage_mode-BOTH"),
    pytest.param(_remote, (67108864, 'A'), "aa03000b0004010000000401f5f355", id="massage_mode-A"),
    pytest.param(_remote, (67108864, 'B'), "aa03000b0004010000000402f4f355", id="massage_mode-B"),
    pytest.param(_remote, (65536, 'BOTH'), "aa03000b0004010000010000f9f355", id="music-BOTH"),
    pytest.param(_remote, (65536, 'A'), "aa03000b0004010000010001f8f355", id="music-A"),
    pytest.param(_remote, (65536, 'B'), "aa03000b0004010000010002f7f355", id="music-B"),
    pytest.param(_remote, (131072, 'BOTH'), "aa03000b0004010000020000f8f355", id="light_toggle-BOTH"),
    pytest.param(_remote, (131072, 'A'), "aa03000b0004010000020001f7f355", id="light_toggle-A"),
    pytest.param(_remote, (131072, 'B'), "aa03000b0004010000020002f6f355", id="light_toggle-B"),
    pytest.param(_remote, (512, 'BOTH'), "aa03000b0004010002000000f8f355", id="massage_timer-BOTH"),
    pytest.param(_remote, (512, 'A'), "aa03000b0004010002000001f7f355", id="massage_timer-A"),
    pytest.param(_remote, (512, 'B'), "aa03000b0004010002000002f6f355", id="massage_timer-B"),
    pytest.param(_remote, (0, 'BOTH'), "aa03000b0004010000000000faf355", id="release-BOTH"),
    pytest.param(_remote, (0, 'A'), "aa03000b0004010000000001f9f355", id="release-A"),
    pytest.param(_remote, (0, 'B'), "aa03000b0004010000000002f8f355", id="release-B"),
    pytest.param(codec.wellness_colour, (0,), "aa0a0100000000d200bb0000008f", id="light_colour-1"),
    pytest.param(codec.wellness_colour, (210,), "aa0a01000000000000bb0000008f", id="light_colour-2"),
    pytest.param(codec.wellness_identity, ('00000000',), "3744304530303030303030303030414235343735", id="initialise-1"),
    pytest.param(codec.wellness_identity, ('12345678',), "3744304530303132333435363738414235344331", id="initialise-2"),
    pytest.param(codec.clock, ([20, 26, 12, 2, 3, 9, 7, 5],), "37333038313431413043303230333039303730353330", id="clock-1"),
    pytest.param(codec.clock, ([20, 25, 12, 31, 3, 23, 59, 58],), "37333038313431393043314630333137334233413944", id="clock-2"),
    pytest.param(_alarm, (1, 6, 30, [0, 1, 2, 3, 4], True), "3742303730313036314530303830334530313939", id="alarm_set-1"),
    pytest.param(_alarm, (6, 23, 59, [5, 6], False), "3742303730363137334230303830343130303634", id="alarm_set-2"),
    pytest.param(codec.clear_alarm, (1,), "3742303730313030303030303030303030303743", id="alarm_clear-1"),
    pytest.param(codec.clear_alarm, (6,), "3742303730363030303030303030303030303737", id="alarm_clear-2"),
))
def test_wire_vector(builder: Callable[..., bytes], args: tuple[object, ...], expected: str) -> None:
    assert builder(*args) == bytes.fromhex(expected)


@pytest.mark.parametrize(("name", "packet", "side", "expected"), (
    ('massage-10-A', "01000000000000000001010000000100000000000000", 'A', 10),
    ('massage-20-B', "01000000000000000000010100000200000000000000", 'B', 20),
    ('massage-30-BOTH', "01000000000000000000010200000000000000000000", 'BOTH', 30),
    ('massage-ignored-side', "01000000000000000001010000000100000000000000", 'B', None),
    ('massage-off', "01000000000000000001000200000100000000000000", 'A', 0),
    ('massage-zero-first-byte', "00000000000000000001010000000100000000000000", 'A', None),
    ('massage-unknown-timer', "0100000000000000000101ff00000100000000000000", 'A', None),
    ('massage-ignored-length', "010000", 'A', None),
    ('hardware-version-normal', "8e00000000020500", None, '2.05'),
    ('hardware-version-empty', "8e00000000100500", None, ''),
))
def test_parser_vector(name: str, packet: str, side: str | None, expected: int | str | None) -> None:
    data = bytes.fromhex(packet)
    result = codec.wellness_hardware_version(data) if side is None else codec.wellness_timer(data, _SIDES[side])
    assert result == expected, name
