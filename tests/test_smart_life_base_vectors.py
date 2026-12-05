"""Exact Smart Life Base 1.0.0 wire and remote feedback fixtures."""

from collections.abc import Callable, Sequence

import pytest

from custom_components.adjustable_bed.codec import sleep_assistant as codec
from custom_components.adjustable_bed.profiles import smart_life_base as app


def _alarm(slot: int, hour: int, minute: int, position: int, days: Sequence[int], enabled: int) -> bytes:
    mask = sum(1 << ((day + 1) % 7) for day in days)
    return codec.alarm(slot, hour, minute, str(position), mask, enabled == 1)


def _calibration(queue: str, king: str) -> bytes:
    return codec.out_of_bed(queue, king, opcode=0x74)


@pytest.mark.parametrize(("builder", "args", "literal"), (
    pytest.param(app.key_frame, (0,), "aa03000a00040100000000faf355", id="zero"),
    pytest.param(app.key_frame, (1,), "aa03000a00040101000000f9f355", id="head_up"),
    pytest.param(app.key_frame, (2,), "aa03000a00040102000000f8f355", id="head_down"),
    pytest.param(app.key_frame, (4,), "aa03000a00040104000000f6f355", id="foot_up"),
    pytest.param(app.key_frame, (8,), "aa03000a00040108000000f2f355", id="foot_down"),
    pytest.param(app.key_frame, (256,), "aa03000a00040100010000f9f355", id="massage_all"),
    pytest.param(app.key_frame, (512,), "aa03000a00040100020000f8f355", id="massage_timer"),
    pytest.param(app.key_frame, (1024,), "aa03000a00040100040000f6f355", id="massage_foot_up"),
    pytest.param(app.key_frame, (2048,), "aa03000a00040100080000f2f355", id="massage_head_up"),
    pytest.param(app.key_frame, (4096,), "aa03000a00040100100000eaf355", id="zero_g"),
    pytest.param(app.key_frame, (8192,), "aa03000a00040100200008d2f355", id="relax"),
    pytest.param(app.key_frame, (16384,), "aa03000a00040100400008b2f355", id="tv"),
    pytest.param(app.key_frame, (32768,), "aa03000a000401008000007af355", id="anti_snore_position"),
    pytest.param(app.key_frame, (65536,), "aa03000a00040100000100f9f355", id="memory"),
    pytest.param(app.key_frame, (131072,), "aa03000a00040100000200f8f355", id="light"),
    pytest.param(app.key_frame, (8388608,), "aa03000a000401000080007af355", id="massage_head_down"),
    pytest.param(app.key_frame, (16777216,), "aa03000a00040100000001f9f355", id="massage_foot_down"),
    pytest.param(app.key_frame, (134217728,), "aa03000a00040100000008f2f355", id="flat"),
    pytest.param(lambda: codec.ALARM_QUERY, (), "37313032303630363830", id="alarm_query"),
    pytest.param(lambda: codec.ANTI_SNORE_QUERY, (), "373930333136303230313641", id="anti_snore_query"),
    pytest.param(codec.serial_identity, ('01020304',), "3744304530303034303330323031414235343642", id="session_01020304"),
    pytest.param(codec.serial_identity, ('99105020',), "3744304530303134333230413633414235344332", id="session_99105020"),
    pytest.param(codec.clock, ([20, 26, 12, 2, 3, 13, 14, 15],), "37333038313431413043303230333044304530463142", id="clock_12"),
    pytest.param(codec.clock, ([20, 26, 1, 15, 4, 23, 59, 58],), "37333038313431413031304630343137334233414236", id="clock_1"),
    pytest.param(_alarm, (1, 6, 30, 0, [0, 4, 6], 1), "3742303730313036314530303130323330313234", id="alarm_1"),
    pytest.param(_alarm, (6, 20, 45, 1, [], 0), "3742303730363134324430303033303030303333", id="alarm_6"),
    pytest.param(codec.clear_alarm, (1,), "3742303730313030303030303030303030303743", id="clear_alarm_1"),
    pytest.param(codec.clear_alarm, (6,), "3742303730363030303030303030303030303737", id="clear_alarm_6"),
    pytest.param(codec.anti_snore, (0, 8, 10, 12, 14), "373831353030303030303030303030303030303030303030303030303030303030303732", id="anti_snore_0"),
    pytest.param(codec.anti_snore, (1, 8, 10, 12, 14), "373831353031303830303030304130303030304530303030303030303030304330303435", id="anti_snore_1"),
    pytest.param(codec.anti_snore, (2, 8, 10, 12, 14), "373831353032303030383030303030413030303030453030303030303030304330303434", id="anti_snore_2"),
    pytest.param(codec.anti_snore, (3, 8, 10, 12, 14), "373831353033303030303038303030303041303030303045303030303030304330303433", id="anti_snore_3"),
    pytest.param(codec.bed_calibration, (4660, 165, 43981, 239), "aa050109003412a5cdabef9e55", id="bed_type_4660"),
    pytest.param(codec.bed_calibration, (100, 20, 200, 30), "aa05010900640014c8001e9255", id="bed_type_100"),
    pytest.param(codec.gain, ('0', '2a'), "3735303432413030324130303332", id="enlarge_0"),
    pytest.param(codec.gain, ('1', '2a'), "3735303432413030324130303332", id="enlarge_1"),
    pytest.param(_calibration, ('12345678ABCDEF00', '9988776601020304'), "3734313331323334353637384142434445463030393938383737363630313032303330344635", id="out_of_bed"),
    pytest.param(codec.storage_query, (), "3631303437333635334433463436", id="storage_query"),
    pytest.param(codec.storage, (0,), "3630303437333635334430303836", id="storage_off"),
    pytest.param(codec.storage, (1,), "3630303437333635334430313835", id="storage_on"),
    pytest.param(app.key_frame, (16,), "aa03000a00040110000000eaf355", id="tilt_up"),
    pytest.param(app.key_frame, (32,), "aa03000a00040120000000daf355", id="tilt_down"),
    pytest.param(app.key_frame, (64,), "aa03000a00040140000000baf355", id="lumbar_up"),
    pytest.param(app.key_frame, (128,), "aa03000a000401800000007af355", id="lumbar_down"),
    pytest.param(app.key_frame, (33554432,), "aa03000a00040100000002f8f355", id="unbound_bit25"),
    pytest.param(app.key_frame, (536870912,), "aa03000a00040100000020daf355", id="aromatherapy"),
))
def test_bytes(builder: Callable[..., bytes], args: tuple[object, ...], literal: str) -> None:
    assert builder(*args) == bytes.fromhex(literal)


@pytest.mark.parametrize(("packet", "minutes", "light"), (
    pytest.param("dd0000000000000000000000000000ff000000", 0, False, id="RX-remote-19-00"),
    pytest.param("dd000000000000000000000000004001000000", 10, True, id="RX-remote-19-40"),
    pytest.param("dd000000000000000000000000008002000000", 20, False, id="RX-remote-19-80"),
    pytest.param("dd00000000000000000000000000c003000000", 30, False, id="RX-remote-19-C0"),
    pytest.param("02000000000000000000000000000002000000", 20, None, id="RX-timer-with-other-header-19"),
    pytest.param("dd000000000000000000000000000000ff0000000000", 0, False, id="RX-remote-22-00"),
    pytest.param("dd000000000000000000000000000040010000000000", 10, True, id="RX-remote-22-40"),
    pytest.param("dd000000000000000000000000000080020000000000", 20, False, id="RX-remote-22-80"),
    pytest.param("dd0000000000000000000000000000c0030000000000", 30, False, id="RX-remote-22-C0"),
    pytest.param("02000000000000000000000000000000020000000000", 20, None, id="RX-timer-with-other-header-22"),
))
def test_remote_feedback(packet: str, minutes: int, light: bool | None) -> None:
    assert codec.ergoguest_remote_fields(bytes.fromhex(packet)) == (minutes, light)
