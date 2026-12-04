"""Thomas Cole Sleep 1.0.1 (2) vectors for the existing Richmat wire helpers."""

import pytest

from custom_components.adjustable_bed.beds.richmat_mh import protocol as mh


@pytest.mark.parametrize(
    ("opcode", "mode", "expected"),
    [
        (0x24, 0, "6e01002493"),  # Head up
        (0x24, 1, "6e01012494"),
        (0x25, 0, "6e01002594"),  # Head down
        (0x31, 1, "6e010131a1"),  # Flat on the y5rm legacy layout
        (0x2E, 1, "6e01012e9e"),  # Memory 1 recall
        (0x2B, 1, "6e01012b9b"),  # Memory 1 save
        (0x2F, 1, "6e01012f9f"),  # Memory 2 recall
        (0x2C, 1, "6e01012c9c"),  # Memory 2 save
    ],
)
def test_legacy_key_bytes(opcode: int, mode: int, expected: str) -> None:
    assert mh.control_frame(opcode, mode).hex() == expected


def test_release_bytes_follow_mode() -> None:
    assert mh.stop_frame(0).hex() == "6e01006edd"
    assert mh.stop_frame(2).hex() == "6e01026edf"


@pytest.mark.parametrize(
    ("reply", "version"),
    [("6e900001ff", "0001"), ("6e900002ff", "0002"), ("6e90000200", None)],
)
def test_version_signature(reply: str, version: str | None) -> None:
    assert mh.TX_VERSION.hex() == "6e9a000008"
    expected = [mh.Event("version", version)] if version else []
    assert mh.Classifier("legacy", extended_versions=True).feed(bytes.fromhex(reply)) == expected


@pytest.mark.parametrize(
    ("reply", "events"),
    [
        ("5e1b000100000000000000000000000000000000000000000000000000007a", ["waist_init"]),
        ("5e1b0001000000000000000000000000000000000000000000000000000000", []),
        ("5e1b0000000000000000000000000000000000000000000000000000000079", []),
        ("5e1b00010000000000000000000000000000000000000000000000000000", []),
        ("5e1a0001000000000000000000000000000000000000000000000079", ["init", "mattress_init"]),
    ],
)
def test_accessory_reply_gates(reply: str, events: list[str]) -> None:
    assert [event.kind for event in mh.Classifier("revive").feed(bytes.fromhex(reply))] == events


def test_waist_write_bytes() -> None:
    left, right, both = (mh.WAIST_SIDES[side] for side in ("left", "right", "both"))
    assert mh.TX_WAIST_MATTRESS.hex() == "5e1b00017a"
    assert mh.waist_frame(mh.WAIST_MODE, 7).hex() == "5e03010769"
    assert mh.waist_frame(mh.WAIST_MODE, 0).hex() == "5e03010062"
    assert mh.waist_frame(left[0], mh.WAIST_HEAT["2_hours"]).hex() == "5e03020164"
    assert mh.waist_frame(right[1], mh.WAIST_PRESSURE["level_2"]).hex() == "5e03060269"
    assert mh.waist_frame(both[2], mh.WAIST_DURATION["30_minutes"]).hex() == "5e030a036e"
    assert mh.waist_frame(mh.WAIST_ALARM, left[3]).hex() == "5e030b107c"
    assert mh.waist_frame(mh.WAIST_ALARM, right[3]).hex() == "5e030b117d"
    assert mh.waist_frame(mh.WAIST_ALARM, both[3]).hex() == "5e030b127e"
    assert mh.waist_alarm_frame(2, both[4], 2, 6, 30, 7, 21).hex() == "5e030b020302061e0715b3"
