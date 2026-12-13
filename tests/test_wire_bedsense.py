"""Independent FFE1 checks against BedSense 1.8's repaired command matrix."""

from collections import defaultdict
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.bedsense import BedSense, build

_FFE1 = "0000ffe1-0000-1000-8000-00805f9b34fb"
_RELEASE = "ffffffff0500000000d700"  # C017
_SAVE = "ffffffff050000a00a2f07"  # C032
_CLEAR = "ffffffff050000af0a2af7"  # C033
_RECALL = "ffffffff050000a10a2e97"  # C034
_Q_DEFAULT = ("1600097ec2", "1f0009aec0", "2800091f0e", "310009cec9", "3a0009bf0b")
_Q_68 = ("1400035f05", "1c0003dec7", "2400035f0a", "2c0003dec8", "3a0009bf0b")
_Q_7 = ("1800039f06", "2000031ecb", "2800039f09", "3000031f0e", "3800039ecc")


def test_receiver_rejects_changed_query_trailer_and_requires_release_and_saved_memory() -> None:
    recipe = build(Route("bedsense", "bedsense_6", "unrelated-case-label", {}, {}))
    assert recipe is not None and isinstance(recipe.bed, BedSense)
    bed = recipe.bed
    notify = Mock()

    def write(frame: str, ms: int = 3100) -> None:
        bed.respond("write", _FFE1, bytes.fromhex(frame), ms, notify)

    bed.respond("subscribe", _FFE1, b"", 0, notify)
    assert bed.respond("read", _FFE1, b"", 200, notify) == b""
    with pytest.raises(ValueError, match="memory query for this layout or order"):
        write("ffffffff03001400035f04", 2000)
    for index, query in enumerate(_Q_68):
        write("ffffffff0300" + query, 2000 + 200 * index)
    with pytest.raises(ValueError, match="unsupported BedSense control"):
        write("ffffffff05000000065702")  # C013 TYPE 8 only in this query group.
    write("ffffffff05000000039701")
    with pytest.raises(ValueError, match="without D7 00 release"):
        bed.respond("before", "-", b"", 3300, notify)
    write(_RELEASE, 3300)
    bed.respond("before", "-", b"", 3307, notify)
    write(_SAVE, 3400)
    write(_RECALL, 3500)
    assert bed.saved == {1} and bed.recalled_slot == 1
    write(_CLEAR, 3600)
    with pytest.raises(ValueError, match="recall before saving"):
        write(_RECALL, 3700)
    assert not bed.saved
    notify.assert_not_called()


@pytest.mark.parametrize("instant", (0, 1))
@pytest.mark.parametrize(
    ("suffix", "layout", "response"),
    [
        ("", 3, False),
        *((f":bedsense_{layout}", layout, False) for layout in range(1, 10)),
        (":props_write", 3, True),
        (":props_wwr", 3, False),
    ],
)
def test_capture_layout_startup_memory_and_leases(
    suffix: str, layout: int, response: bool, instant: int
) -> None:
    fixture = wire_store.load(family="bedsense")
    case = fixture["scenarios"]["bedsense" + suffix]
    wire_store.require_full(case)
    info = case["info"]
    stream = wire_contract.timeline(case, fixture["chars"], instant)
    rows = dict(
        wire_contract.ordered(case["commands"], info["second"]["commands"] if instant else {})
    )
    writes: dict[str, list[tuple[int, str]]] = defaultdict(list)
    for op in stream.operations:
        assert op.characteristic == _FFE1
        if isinstance(op.kind, bool):
            assert op.kind is response
            writes[op.command].append((op.at_ms - rows[op.command]["at_ms"], op.payload.hex()))

    # C065–C079 and the startup read. The wire evidence provides no hardware
    # reply value, position report, clock sync or alarm readback.
    queries = _Q_68 if layout in (6, 8) else _Q_7 if layout == 7 else _Q_DEFAULT
    assert writes["connect"] == [
        (2000 + i * 207, "ffffffff0300" + query) for i, query in enumerate(queries)
    ]
    assert [(op.at_ms, op.kind) for op in stream.operations if isinstance(op.kind, str)] == [
        (0, "notify"),
        (200, "read"),
    ]
    assert info["time_controls"] == []
    assert stream.device == [[200, 2, "value", _FFE1, ""]]
    assert all(row[2] != "position" for row in stream.published)

    for name in ("memory_recall_1", "memory_recall_1:cleared"):
        assert rows[name]["intended"] and rows[name]["error"] == "ValueError"
        assert rows[name]["detail"] == "Save this memory position before recalling it"
        assert not writes[name]
    assert writes["memory_recall_1:saved"] == [(0, _SAVE), (7, _RECALL)]
    assert writes["memory_clear_1:after_recall"] == [(0, _CLEAR)]
    saved_states = {
        (at, value) for at, _, _, key, value in stream.published if key == "bedsense_m1_saved"
    }
    assert (rows["memory_recall_1:saved"]["at_ms"] + 7, True) in saved_states
    assert (rows["memory_clear_1:after_recall"]["at_ms"] + 7, False) in saved_states

    # The default-query local echo carries 00 09 while the M4 parser is armed.
    # It selects the stored Zero Gravity frame even with no device notification.
    zero_g = "ffffffff05000091097a96" if queries == _Q_DEFAULT else "ffffffff05000000091706"
    assert writes["preset_zero_g"] == [(0, zero_g)]
    flat = "ffffffff050000f10fd294" if layout in (6, 8) else "ffffffff0500000008d6c6"
    assert writes["preset_flat"] == [(0, flat)]
    if layout == 8:
        assert [frame for _, frame in writes["cover:rise_and_fall_open"]] == [
            "ffffffff05000000065702",
            _RELEASE,
        ]
        assert not writes["legs_up"] and rows["legs_up"]["intended"]
    if layout == 9:
        assert [frame for _, frame in writes["cover:hip_open"]] == [
            "ffffffff050000000d16c5",
            _RELEASE,
        ]
        assert [frame for _, frame in writes["cover:lift_open"]] == [
            "ffffffff050000000116c0",
            _RELEASE,
        ]
        assert writes["button:bedsense_rise"] == [(0, "ffffffff050000000116c0")]
    assert writes["light_timer_10 hours"] == [(0, "ffffffff050000001b970b")]
    assert writes["massage_timer_cancel"] == [(0, "ffffffff050000001cd6c9")]

    for end, elapsed in (("expire", 2000), ("stop", 1375)):
        name = f"lease:{end}"
        row = rows[name]
        call = row["call"]
        assert (call["mode"], call["duration_ms"], call["renew_after_ms"]) == ("latched", 1200, 800)
        assert (row["ended_ms"], row["before_release"]) == (elapsed, 1)
        expected = [(0, "ffffffff0500000004d6c3"), (elapsed, _RELEASE)]
        if end == "stop":
            expected.append((elapsed + 7, _RELEASE))
        assert writes[name] == expected
