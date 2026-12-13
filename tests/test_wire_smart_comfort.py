"""Compare the Smart Comfort receiver and wire capture with both frozen P1 reports."""

import asyncio
from unittest.mock import Mock

import pytest

from scripts import wire_beds, wire_contract, wire_store
from scripts import wire_snapshot as wire
from scripts.wire_beds.smart_comfort import SmartComfort

_SIG = "-0000-1000-8000-00805f9b34fb"
_WRITE = "0000ffe9" + _SIG
_STATUS = "0000ffe4" + _SIG
_NAME = "0000ff91" + _SIG
_FAMILY = "smart_comfort"

# Literal query and movement vectors from the two reports.
_SYSTEM = "a0b1560000000058"
_DEVICE_0 = "a0b1550000000158"
_DEVICE_2 = "a0b1550000000455"
_HEAD_UP_2 = "e5fe160100040100"
_STOP_2 = "e5fe160000040101"
_STOP_0 = "e5fe160000010104"
_DEVICE_FIELDS = "a0b15500640000001234561e003b"


def _send(bed: SmartComfort, notify: Mock, frame: str, now: int = 0, uuid: str = _WRITE) -> None:
    assert bed.respond("write", uuid, bytes.fromhex(frame), now, notify) == b""


def test_accessory_reports_are_scoped_to_the_addressed_seat() -> None:
    bed, notify = SmartComfort(), Mock()
    _send(bed, notify, _SYSTEM)
    bed.respond("subscribe", _STATUS, b"", 0, notify)
    notify.assert_not_called()
    _send(bed, notify, _SYSTEM)
    notify.assert_called_once_with(_STATUS, bytes.fromhex("a0b15689070707ba"))
    _send(bed, notify, _DEVICE_0)
    notify.assert_called_with(_STATUS, bytes.fromhex(_DEVICE_FIELDS))

    _send(bed, notify, "e5fe1602010404fb")  # Reading light off, SYNARGY seat 2.
    _send(bed, notify, "e5fe1601000108fc")  # Cup off, Synergy seat 0.
    _send(bed, notify, "e5fe1604000410ee")  # Base brightness 4, SYNARGY seat 2.
    _send(bed, notify, "53656174", uuid=_NAME)
    assert bed.name == "Seat"
    assert notify.call_count == 2
    _send(bed, notify, _DEVICE_2)
    notify.assert_called_with(_STATUS, bytes.fromhex("a0b1550064010000123456040054"))
    _send(bed, notify, _DEVICE_0)
    notify.assert_called_with(_STATUS, bytes.fromhex("a0b15500640000011234561e003a"))


def test_motion_release_and_memory_are_seat_scoped() -> None:
    bed, notify = SmartComfort(), Mock()
    bed.respond("subscribe", _STATUS, b"", 0, notify)
    _send(bed, notify, _HEAD_UP_2)
    _send(bed, notify, _HEAD_UP_2, 100)
    _send(bed, notify, _STOP_0, 150)
    notify.assert_not_called()
    _send(bed, notify, _STOP_2, 200)
    raised = bytes.fromhex("b0b1b2c80000800000008000000080a4")
    notify.assert_called_once_with(_STATUS, raised)
    _send(bed, notify, _STOP_2, 500)
    assert notify.call_count == 1

    _send(bed, notify, "e5fe1600400401c1", 500)  # Seat 2 prepare and save memory A.
    _send(bed, notify, "e5fe1601100401f0", 500)
    _send(bed, notify, "e5fe1602000401ff", 500)
    _send(bed, notify, _STOP_2, 700)
    notify.assert_called_with(_STATUS, bytes.fromhex("b0b1b20000008000000080000000806c"))
    _send(bed, notify, "e5fe1601200101e3", 700)  # Seat 0 has no saved memory A.
    assert notify.call_count == 2
    _send(bed, notify, "e5fe1601200401e0", 700)
    notify.assert_called_with(_STATUS, raised)


@pytest.mark.parametrize(("frame", "uuid", "error"), [
    ("e5fe160100040101", _WRITE, "checksum"),
    ("e5fe160100030101", _WRITE, "one seat mask"),  # Correct checksum, broadcast mask.
    (_HEAD_UP_2, _STATUS, "GATT operation"),
])
def test_rejects_altered_commands(frame: str, uuid: str, error: str) -> None:
    notify = Mock()
    with pytest.raises(ValueError, match=error):
        _send(SmartComfort(), notify, frame, uuid=uuid)
    notify.assert_not_called()


@pytest.mark.parametrize(("app", "subscribe_ms"), [("synargy", 500), ("synergy", 0)])
@pytest.mark.parametrize("instant", [0, 1])
def test_snapshot_session_lease_and_feedback(app: str, subscribe_ms: int, instant: int) -> None:
    data = wire_store.load(family=_FAMILY)
    case = data["scenarios"][f"smart_comfort_{app}"]
    commands = case["commands"]
    stream = wire_contract.timeline(case, data["chars"], instant)
    latency = data["capture"]["write_ms"]
    assert case["info"]["time_controls"] == []
    assert stream.operations[:3] == [
        (subscribe_ms, "connect", _STATUS, "notify", b""),
        (subscribe_ms, "connect", _WRITE, True, bytes.fromhex(_SYSTEM)),
        (subscribe_ms + latency, "connect", _WRITE, True, bytes.fromhex(_DEVICE_0)),
    ]
    assert stream.device[:2] == [
        [subscribe_ms + latency, 2, "notify", _STATUS, "a0b15689070707ba", 0],
        [subscribe_ms + 2 * latency, 3, "notify", _STATUS, _DEVICE_FIELDS, 0],
    ]

    def writes(name: str) -> list[tuple[int, str]]:
        start = commands[name]["at_ms"]
        return [(op.at_ms - start, op.payload.hex()) for op in stream.operations
                if op.command == name and op.kind is True and op.characteristic == _WRITE]

    for end, deadline in (("expire", 2000), ("stop", 1375)):
        name = f"lease:{end}"
        period = 100 + latency
        moves = [(at, "e5fe1608000101fc") for at in range(0, deadline, period)]
        # Expiry waits for the refresh loop's next wake. Explicit STOP interrupts it.
        release = moves[-1][0] + period + 100 if end == "expire" else deadline + 100
        cleanup = [(release, _STOP_0)]
        if end == "stop":
            cleanup.append((release + latency, _STOP_0))
        assert commands[name]["ended_ms"] == deadline
        assert commands[name]["before_release"] == len(moves)
        assert writes(name) == moves + cleanup

        start = commands[name]["at_ms"]
        back = [value for at, _, kind, key, value in stream.published
                if start <= at <= start + release + latency and kind == "position" and key == "back"]
        assert len(back) > 2
        assert all(first > second for first, second in zip(back, back[1:], strict=False))

    assert writes("probe:refresh_accessories") == [(0, _DEVICE_0)]
    assert writes("probe:select_seat_2") == [(0, _DEVICE_2)]
    assert writes("probe:seat_2_head")[-1] == (5 * (100 + latency), _STOP_2)
    assert writes("probe:seat_2_head")[0] == (0, _HEAD_UP_2)
    refresh = next(i for i, event in enumerate(stream.device, 1)
                   if stream.operations[event[1] - 1].command == "probe:refresh_accessories")
    updated = {key: value for _, ordinal, kind, key, value in stream.published
               if ordinal == refresh and kind == "state"}
    assert updated == {
        "smart_comfort_read_on": False, "smart_comfort_cup_on": False,
        "smart_comfort_read_brightness": 100, "light_level": 100,
        "under_bed_lights_on": False, "under_bed_lights_rgb": [255, 128, 0],
        # The following select publishes the seat before its query receives a reply.
        "smart_comfort_seat": "2",
    }
    other_seat = next(event for event in stream.device
                      if stream.operations[event[1] - 1].command == "probe:select_seat_2")
    assert other_seat[4] == _DEVICE_FIELDS


def test_file_only_replay_detects_changed_ripple_feedback(monkeypatch: pytest.MonkeyPatch) -> None:
    data = wire_store.load(family=_FAMILY)
    forbidden = Mock(side_effect=AssertionError("used capture inputs during replay"))
    monkeypatch.setattr(wire_beds, "create", forbidden)
    for name in ("plan_commands", "capture_client", "load_inputs"):
        monkeypatch.setattr(wire, name, forbidden)

    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire.replay(data, require_full=True)) == {}
        sid = "smart_comfort_synargy"
        report = next(event for event in data["scenarios"][sid]["info"]["device"]
                      if event[4].startswith("b0b1b2"))
        report[4] = "b0b1b2000000805b2e00802c27008090"  # SYNARGY NEX2, valid checksum.
        assert "published" in runner.run(wire.replay(data, [sid], require_full=True))[sid]
    forbidden.assert_not_called()
