"""Check the Softide receiver against independent P1 report vectors."""

import asyncio
from datetime import datetime, timedelta
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.softide_eebb import SoftideReceiver, build
from scripts.wire_snapshot import replay

_FAMILY = "softide_eebb"
_SIG = "-0000-1000-8000-00805f9b34fb"
_STATUS = "0000fff2" + _SIG
_WRITE = "0000fff6" + _SIG

# Luxury corrected selector-3-1, H tilt-up-0-right, M tx_side_both.
_LUXURY_LEFT = bytes.fromhex("eebb01070000001a0c02152238ffffffffff0000000000000043fff4")
_H_RIGHT = bytes.fromhex("eebb02710000001a0c020a141effffffffff000000000000007bffb6")
_M_BOTH = bytes.fromhex("eebb03070000001a0c02070809ffffffffff00000000000000eeff52")
_M_TIMER = bytes.fromhex("eebb03130000001a0c02070809ffffffffff00000000000000faff52")
_M_OFF = bytes.fromhex("eebb0318000000190a1f173a3bffffffffff000000000000008dff26")
_M_HEAD_3 = bytes.fromhex("eebb031b0000001a0c02070809ffffffffff0000000000000002ffa2")
_M_FOOT_2 = bytes.fromhex("eebb0321000000190a1f173a3bffffffffff0000000000000096ff04")
_BED = bytes.fromhex("ef0242656400000000000000000000000003")
_TIMER_OFF = bytes.fromhex("0000000000000000000000000000ff00")
_TIMER_10 = bytes.fromhex("00000000000000000000000000000100")


def _receiver(bed_type: str, side: str) -> SoftideReceiver:
    recipe = build(Route(bed_type, None, "arbitrary-label", {}, {"softide_bed_side": side}))
    assert recipe is not None and isinstance(recipe.bed, SoftideReceiver)
    return recipe.bed


@pytest.mark.parametrize(
    ("bed_type", "side", "literal"),
    [
        ("luxury_20_remote", "both", _LUXURY_LEFT),
        ("softide_ble_h", "right", _H_RIGHT),
        ("softide_ble_m", "both", _M_BOTH),
    ],
)
def test_directional_vectors_refresh_and_expire(bed_type: str, side: str, literal: bytes) -> None:
    bed = _receiver(bed_type, side)
    notify = Mock()
    for at in (0, 190, 380):
        assert bed.respond("write", _WRITE, literal, at, notify) == b""
        assert bed.moving == literal[3]
    notify.assert_not_called()
    bed.respond("before", "-", b"", 759, notify)
    assert bed.moving == literal[3]
    bed.respond("before", "-", b"", 760, notify)
    assert bed.moving is None


def test_timer_report_reflects_state_without_a_write_reply() -> None:
    bed, notify = _receiver("softide_ble_m", "both"), Mock()
    bed.respond("subscribe", _STATUS, b"", 0, notify)
    notify.assert_called_once_with(_STATUS, _TIMER_OFF)
    bed.respond("write", _WRITE, _M_HEAD_3, 7, notify)
    bed.respond("write", _WRITE, _M_FOOT_2, 7, notify)
    assert (bed.head_level, bed.foot_level) == (3, 2)
    bed.respond("write", _WRITE, _M_TIMER, 7, notify)
    assert notify.call_count == 1
    bed.respond("before", "-", b"", 7, notify)
    notify.assert_called_with(_STATUS, _TIMER_10)
    bed.respond("write", _WRITE, _M_OFF, 14, notify)
    assert (bed.head_level, bed.foot_level) == (0, 0)
    bed.respond("before", "-", b"", 14, notify)
    notify.assert_called_with(_STATUS, _TIMER_OFF)
    bed.respond("write", _WRITE, _BED, 21, notify)
    assert bed.name == b"Bed"
    assert notify.call_count == 3


def test_rejects_bad_checksum_wrong_side_and_unsupported_axis() -> None:
    bed, notify = _receiver("softide_ble_m", "right"), Mock()
    with pytest.raises(ValueError, match="checksum"):
        bed.respond("write", _WRITE, _M_BOTH[:-1] + b"\x53", 0, notify)
    with pytest.raises(ValueError, match="selector 3 for route 2"):
        bed.respond("write", _WRITE, _M_BOTH, 0, notify)
    with pytest.raises(ValueError, match="control key 71"):
        bed.respond("write", _WRITE, _H_RIGHT, 0, notify)
    assert bed.moving is None
    notify.assert_not_called()


@pytest.mark.parametrize(
    ("sid", "side", "rename"),
    [
        ("luxury_20_remote", 1, False),
        ("softide_ble_h", 1, True),
        ("softide_ble_h:right", 2, True),
        ("softide_ble_h:both", 3, True),
        ("softide_ble_m", 1, True),
        ("softide_ble_m:right", 2, True),
        ("softide_ble_m:both", 3, True),
    ],
)
@pytest.mark.parametrize(
    ("instant", "wall"),
    [
        (0, datetime(2026, 1, 2, 3, 4, 5)),
        (1, datetime(2026, 7, 16, 2, 19, 56)),
    ],
)
def test_snapshot_setup_time_bytes_and_both_lease_endings(
    sid: str,
    side: int,
    rename: bool,
    instant: int,
    wall: datetime,
) -> None:
    snapshot = wire_store.load(family=_FAMILY)
    case = snapshot["scenarios"][sid]
    stream = wire_contract.timeline(case, snapshot["chars"], instant)
    assert [op for op in stream.operations if op.command == "connect"] == [
        (0, "connect", _STATUS, "notify", b""),
    ]
    assert case["info"]["time_controls"] == []
    assert [e for e in stream.published if e[2] == "position"] == []
    timer = [(row[1], row[4]) for row in stream.published if row[3] == "massage_timer"]
    assert timer == [(1, 0), (2, 10), (3, 20), (4, 30)]
    assert stream.device[0][1:] == [1, "notify", _STATUS, _TIMER_OFF.hex(), 0]
    assert stream.device[1][1:] == [
        "before:massage_timer_20",
        "notify",
        _STATUS,
        _TIMER_10.hex(),
        0,
    ]

    writes = [op for op in stream.operations if op.characteristic == _WRITE]
    assert all(op.kind is True for op in writes)
    extra_axes = {0x71, 0x72, 0x73, 0x74}
    assert {op.payload[3] for op in writes} & extra_axes == (
        set() if case["info"]["bed_type"] == "softide_ble_m" else extra_axes
    )
    names = [op.payload for op in writes if op.command == "rename_device"]
    assert names == ([_BED] if rename else [])
    for op in writes:
        if op.command == "rename_device":
            continue
        assert op.payload[2] == side
        now = wall + timedelta(milliseconds=op.at_ms)
        assert op.payload[7:13] == bytes(
            (now.year - 2000, now.month, now.day, now.hour, now.minute, now.second)
        )

    for end, deadline in (("expire", 2000), ("stop", 1375)):
        command = f"lease:{end}"
        row = case["commands"][command]
        assert row["call"]["mode"] == "stream"
        assert (row["call"]["duration_ms"], row["call"]["renew_after_ms"]) == (1100, 900)
        assert row["ended_ms"] == deadline
        refresh = [
            (op.at_ms - row["at_ms"], op.payload[3]) for op in writes if op.command == command
        ]
        assert refresh == [(at, 0x07) for at in range(0, deadline, 190)]
        assert row["before_release"] == len(refresh)
    assert not any(op.command == "background" for op in stream.operations)


def test_replay_detects_timer_update_suppressed_by_bit_five() -> None:
    snapshot = wire_store.load(family=_FAMILY)
    sid = "softide_ble_h"
    case = snapshot["scenarios"][sid]
    assert case["info"]["device"][1][4] == _TIMER_10.hex()
    # H feedback-20-01: same timer value, but the flag suppresses the update.
    case["info"]["device"][1][4] = "00000000000000000000000000200100"
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(replay(snapshot, [sid], require_full=True))[sid].startswith("published")
