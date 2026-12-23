"""The ZLEEP AI codec against the app's frozen messages."""

from __future__ import annotations

import json

import pytest

from custom_components.adjustable_bed.codec import sino
from custom_components.adjustable_bed.codec import zleep as wire
from custom_components.adjustable_bed.codec.zleep import Alarm, Property
from custom_components.adjustable_bed.profiles import zleep as app
from tests.zleep_vectors import ADVERTISEMENT, FRAMES, HANDSHAKES


def encode(message: dict) -> bytes:
    """Rebuild a frozen message through the codec's own builders."""
    params = message["params"]
    if message["method"] == "action":
        return wire.action(params["siid"], params["aiid"])
    if message["method"] == "get_status":
        return wire.query(Property(int(p["siid"]), int(p["piid"])) for p in params)
    (item,) = params
    return wire.control(Property(item["siid"], item["piid"]), item["value"])


@pytest.mark.parametrize("name", FRAMES)
def test_codec_reproduces_every_frozen_message(name: str) -> None:
    frame = FRAMES[name][1]
    assert encode(json.loads(frame)) == frame.encode() + b"\r\n"


def test_the_sino_codec_cannot_carry_this_app() -> None:
    """Same properties, other bytes: this app names a device and numbers reads as text."""
    write = FRAMES["bed_back_up"][1].encode() + b"\r\n"
    read = FRAMES["mat_left_yoga_read_1"][1].encode() + b"\r\n"
    assert sino.control(11, 1, 1) != write and sino.query((6, 2)) != read


@pytest.mark.parametrize(("address", "challenge", "answer"), HANDSHAKES)
def test_handshake(address: str, challenge: str, answer: str) -> None:
    raw = bytes.fromhex(challenge)
    assert wire.hello(bytes.fromhex(address)).hex() == "80" + address
    assert wire.is_challenge(raw) and wire.handshake_result(raw) is None
    assert wire.answer(bytes.fromhex(address), raw).hex() == answer
    assert wire.handshake_result(b"\x83\x01") is True
    assert wire.handshake_result(b"\x83\x00") is wire.handshake_result(b"\x83") is False


def test_every_program_number_names_its_product() -> None:
    data = bytes.fromhex(ADVERTISEMENT)
    for profile in app.PROFILES.values():
        for program in profile.programs:
            record = data[:12] + bytes.fromhex(program) + data[16:]
            found = app.identify({wire.ADVERTISEMENT.upper(): record})
            assert found is not None and found[0] is profile
            assert found[1].address.hex() == "a1b2c3d4e5f6" and found[1].main
    secondary = data[:2] + b"\xff" * 4 + data[6:]
    found = app.identify({wire.ADVERTISEMENT: secondary})
    assert found is not None and not found[1].main
    older = b"\x01" + data[1:]
    found = app.identify({wire.ADVERTISEMENT: older})
    assert found is not None and found[1].main
    for other in (data[:-1], b"\x02" + data[1:], data[:12] + bytes(4) + data[16:], b""):
        assert app.identify({wire.ADVERTISEMENT: other}) is None
    assert app.identify(None) is app.identify({"other": data}) is None


def test_a_manufacturer_record_names_the_address_first() -> None:
    data = {wire.ADVERTISEMENT: bytes.fromhex(ADVERTISEMENT)}
    for extra in (1, 2, 6):
        found = app.identify(data, {wire.COMPANY: bytes.fromhex("1234f6e5d4c3b2a1") + bytes(extra)})
        assert found is not None and found[1].address.hex() == "f6e5d4c3b2a1"
    for other in ({wire.COMPANY: bytes(8)}, {0x55AA: bytes(9)}):
        found = app.identify(data, other)
        assert found is not None and found[1].address.hex() == "a1b2c3d4e5f6"


def test_replies_survive_any_fragmentation() -> None:
    message = b'{"method":"get_status_reply","params":[{"siid":10,"piid":1,"value":"4{2\\"","code":0}]}'
    stream = b"\x87xx" + message + b"\r\n" + b'{"method":"control_reply","params":[]}\r\n'
    for size in (1, 7, 20, len(stream)):
        parser = wire.Replies()
        found = [
            item
            for start in range(0, len(stream), size)
            for item in parser.feed(stream[start : start + size], 0)
        ]
        assert [raw for raw, _ in found] == [message, b'{"method":"control_reply","params":[]}']
        assert wire.reports(found[0][1]) == [(Property(10, 1), '4{2"')]
        assert wire.reports(found[1][1]) == []
        assert not parser.pending


def test_a_stale_or_malformed_message_is_dropped() -> None:
    good = b'{"method":"x","params":[{"siid":"3","piid":"8","value":1}]}'
    for start, later in ((b'{"a":[1', 5.0), (b'{"a":]', 0), (b"{" * 65, 0), (b"{" + b" " * 0x10000, 0), (b"{x}", 0)):
        parser = wire.Replies()
        assert parser.feed(start, 0) == []
        assert [wire.reports(m) for _, m in parser.feed(good, later)] == [[(Property(3, 8), 1)]]


def test_only_accepted_values_are_reported() -> None:
    params = [
        {"siid": 3, "piid": 1, "value": 1, "code": -4004}, {"siid": 3, "piid": 1, "code": 0},
        {"siid": "x", "piid": 1, "value": 1}, "text", {"siid": 3, "piid": 2, "value": 9, "code": "0"},
    ]
    assert wire.reports({"method": "event", "params": params}) == [(Property(3, 2), 9)]
    for method in ("control_reply", "action_reply"):
        assert wire.reports({"method": method, "params": params}) == []
    assert wire.reports({"method": "event", "params": {"siid": 3}}) == []


@pytest.mark.parametrize(("value", "kind", "low", "high", "expected"), (
    (150, int, None, 100, 100), ("5", int, 10, 100, 10), (True, bool, None, None, True),
    ("0", bool, None, None, False), ("on", bool, None, None, None), ("", int, 0, 5, None),
    (3.5, int, None, None, None), ("02be071e01", str, None, None, "02be071e01"),
))
def test_reported_values_take_their_type_and_range(value, kind, low, high, expected) -> None:
    assert wire.convert(value, kind, low, high) == expected


def test_alarm_records() -> None:
    weekly = Alarm(True, True, 0b0111110, 7, 30, 1)
    assert weekly.encode() == "02be071e01" and Alarm.parse("02be071e01") == weekly
    assert Alarm.parse("0208071e01") == Alarm(True, False, 8, 7, 30, 1)
    assert Alarm.parse("00be071e01") == Alarm(False, True, 0b0111110, 7, 30, 1)
    for text in ("", "0000000000", "0280071e01", "02be181e01", "02be073c01", "02be07", "xx"):
        assert Alarm.parse(text) is None


def test_refresh_reads_what_the_apps_live_page_reads() -> None:
    """The order the app reads in, split over messages of four."""
    for key, prefix in (("a6", "mat_a6"), ("a12", "mat_both"), ("a8", "mat_both"), ("p1", "pil")):
        frozen = [
            (int(p["siid"]), int(p["piid"]))
            for name, (_, frame) in FRAMES.items() if name.startswith(prefix + "_refresh_")
            for p in json.loads(frame)["params"]
        ]
        assert list(app.PROFILES[key].refresh) == frozen
