"""BedSense 1.8 P1, including the corrected TYPE 9 and light selectors."""

from collections import defaultdict
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.bedsense import BedSense, build

_FFE1 = "0000ffe1-0000-1000-8000-00805f9b34fb"
_FIRST = "0000fff0-0000-1000-8000-00805f9b34fb"
_LAST = "0000ffff-0000-1000-8000-00805f9b34fb"
_RELEASE = "ffffffff0500000000d700"  # C017
_SAVE = "ffffffff050000a00a2f07"  # C032
_CLEAR = "ffffffff050000af0a2af7"  # C033
_RECALL = "ffffffff050000a10a2e97"  # C034
_Q_DEFAULT = ("1600097ec2", "1f0009aec0", "2800091f0e", "310009cec9", "3a0009bf0b")
_Q_68 = ("1400035f05", "1c0003dec7", "2400035f0a", "2c0003dec8", "3a0009bf0b")
_Q_7 = ("1800039f06", "2000031ecb", "2800039f09", "3000031f0e", "3800039ecc")


def test_receiver_checks_endpoint_layout_release_and_saved_memory() -> None:
    layout = {"services": {_LAST: [_FFE1]}}
    recipe = build(Route("bedsense", "bedsense_6", "unrelated-case-label", layout, {}))
    assert recipe is not None and isinstance(recipe.bed, BedSense)
    bed = recipe.bed
    notify = Mock()

    def write(frame: str, ms: int = 3100) -> None:
        bed.respond("write", _FFE1, bytes.fromhex(frame), ms, notify)

    bed.respond("subscribe", _FFE1, b"", 0, notify)
    assert bed.respond("read", _FFE1, b"", 200, notify) == b""
    with pytest.raises(ValueError, match="last FFE1"):
        bed.respond_gatt("write", _FIRST, _FFE1, bytes.fromhex(_RELEASE), 500, notify)
    with pytest.raises(ValueError, match="premature"):
        write("ffffffff03001400035f05", 1999)
    with pytest.raises(ValueError, match="memory query"):
        write("ffffffff03001400035f04", 2000)
    for index, query in enumerate(_Q_68):
        write("ffffffff0300" + query, 2000 + 200 * index)
    with pytest.raises(ValueError, match="unsupported BedSense control"):
        write("ffffffff05000000065702")  # TYPE 8 only in this query group.
    write("ffffffff05000000039701")
    with pytest.raises(ValueError, match="without D7 00 release"):
        bed.respond("before", "-", b"", 3300, notify)
    write(_RELEASE, 3300)
    bed.respond("before", "-", b"", 3307, notify)
    write(_SAVE, 3400)
    write(_RECALL, 3500)
    write(_CLEAR, 3600)
    with pytest.raises(ValueError, match="recall before saving"):
        write(_RECALL, 3700)
    notify.assert_not_called()
    reason = "Save this memory position before recalling it"
    assert bed.intended("memory_recall_1:saved", "ValueError", reason, declared=True) is None
    assert bed.intended("memory_recall_1", "ValueError", "changed", declared=True) is None


@pytest.mark.parametrize("instant", (0, 1))
@pytest.mark.parametrize(
    ("suffix", "layout", "response"),
    [
        ("", 3, False),
        *((f":bedsense_{layout}", layout, False) for layout in range(1, 10)),
        (":props_write", 3, True),
        (":props_wwr", 3, False),
        (":jq_d", 2, False),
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
    overlay = info["second"] if instant else {}
    rows = dict(wire_contract.ordered(case["commands"], overlay.get("commands", {})))
    writes: dict[str, list[tuple[int, str]]] = defaultdict(list)
    duplicate = suffix == ":jq_d"
    services = overlay.get("gatt_services", info.get("gatt_services", {}))
    for i, op in enumerate(stream.operations, 1):
        assert op.characteristic == _FFE1
        if isinstance(op.kind, bool):
            assert op.kind is response
            if duplicate:
                assert services[str(i)] == _LAST
            writes[op.command].append((op.at_ms - rows[op.command]["at_ms"], op.payload.hex()))

    # C065-C079. Each serialized write costs 7 ms in addition to the 200 ms gap.
    queries = _Q_68 if layout in (6, 8) else _Q_7 if layout == 7 else _Q_DEFAULT
    assert writes["connect"] == [
        (2000 + i * 207, "ffffffff0300" + query) for i, query in enumerate(queries)
    ]
    roles = 2 if duplicate else 1
    assert [
        (op.at_ms, op.kind)
        for op in stream.operations
        if op.command == "connect" and isinstance(op.kind, str)
    ] == [(0, "notify")] * roles + [(200, "read")] * roles
    assert info["time_controls"] == []
    assert not any(row[2] == "position" for row in stream.published)
    assert not overlay.get("interrupted_writes", info.get("interrupted_writes"))

    if duplicate:
        assert [services[str(i)] for i in range(1, 5)] == [_FIRST, _LAST] * 2
        assert writes["memory_recall_1"] == writes["after_reconnect:recall"] == [(0, _RECALL)]
        assert writes["probe:background_tap"] == [(0, "ffffffff0500000000d814")]
        loss = rows["fault:link_loss"]
        assert loss["intended"] and loss["elapsed_ms"] == 1007
        assert writes["fault:link_loss"] == [(0, "ffffffff05000000039701")]
        assert [
            loss["at_ms"] + 300,
            "before:fault:link_loss",
            "disconnect",
            "-",
            "",
            "link_loss",
        ] in stream.device
        assert rows["reconnect:fault:link_loss"]["handles"] == [[258, _FFE1], [260, _FFE1]]
        assert writes["reconnect:fault:link_loss"] == writes["connect"]
        assert writes["after_reconnect:back_up"] == [
            (0, "ffffffff05000000039701"),
            (1007, _RELEASE),
        ]
    else:
        assert rows["memory_recall_1"]["intended"] and not writes["memory_recall_1"]
    assert writes["button:bedsense_clear_m1"] == [(0, _CLEAR)]
    assert rows["memory_recall_1:cleared"]["intended"] and not writes["memory_recall_1:cleared"]
    assert writes["memory_save_1"] == [(0, _SAVE)]
    assert writes["memory_recall_1:saved"] == [(0, _RECALL)]
    for action, value in (("button:bedsense_clear_m1", False), ("memory_save_1", True)):
        assert any(
            t == rows[action]["at_ms"] + 7 and key == "bedsense_m1_saved" and saved is value
            for t, _, _, key, saved in stream.published
        )

    triggers = []
    for n, (at, trigger, kind, uuid, data, *sub) in enumerate(stream.device, 1):
        if kind != "notify":
            continue
        op = stream.operations[trigger - 1]
        assert (at, uuid) == (op.at_ms + 7, _FFE1)
        assert [at, n, "state", "bedsense_state_source", "notification"] in stream.published
        if data == "00aa":
            triggers.append((op.command, sub))
            assert op.payload.hex() == "ffffffff03002800091f0e"
            assert [at, n, "state", "bedsense_m1_saved", True] in stream.published
        elif data == "0221":
            # Both massage zones update the head bar in the app.
            assert op.command == "button:bedsense_massage_foot_up"
            assert op.payload.hex() == "ffffffff0500000012570d"
            assert [at, n, "state", "bedsense_head_bar", 20] in stream.published
    assert triggers == ([("connect", [1]), ("reconnect:fault:link_loss", [3])] if duplicate else [])
    assert [row[4] for row in stream.device if row[2] == "notify" and row[4] != "00aa"] == [
        "011e",
        "0100",
        "0221",
        "0200",
        "0325",
        "0324",
    ]

    # Local echo of the default M1 query contains 00 09 while M4 is armed.
    zero_g = "ffffffff05000091097a96" if queries == _Q_DEFAULT else "ffffffff05000000091706"
    assert writes["preset_zero_g"] == [(0, zero_g)]
    flat = "ffffffff050000f10fd294" if layout in (6, 8) else "ffffffff0500000008d6c6"
    assert writes["preset_flat"] == [(0, flat)]
    if layout == 8:
        assert writes["cover:rise_and_fall_open"] == [
            (0, "ffffffff05000000065702"),
            (1007, _RELEASE),
        ]
        assert not writes["legs_up"] and rows["legs_up"]["intended"]
    if layout == 9:
        assert writes["cover:hip_open"] == [(0, "ffffffff050000000d16c5"), (1007, _RELEASE)]
        assert writes["cover:lift_open"] == [(0, "ffffffff050000000116c0"), (1007, _RELEASE)]
        assert writes["button:bedsense_rise"] == [(0, "ffffffff050000000116c0")]
    assert writes["light_timer_10 min"] == [(0, "ffffffff050000001916ca")]
    assert writes["light_timer_8 hours"] == [(0, "ffffffff050000001a56cb")]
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


async def test_replay_rejects_m2_indicator_in_place_of_saved_m1() -> None:
    snapshot = wire_store.load(family="bedsense")
    sid = "bedsense:jq_d"
    assert await wire_snapshot.replay(snapshot, [sid], require_full=True) == {}
    event = next(row for row in snapshot["scenarios"][sid]["info"]["device"] if row[4] == "00aa")
    event[4] = "00ab"
    failures = await wire_snapshot.replay(snapshot, [sid], require_full=True)
    assert "memory_recall_1" in failures[sid]
