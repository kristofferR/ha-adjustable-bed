"""ISleep P1 literal examples from the accepted 1.6.3 revision 002 report."""

from collections import defaultdict

import pytest

from scripts import wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.isleep import build
from scripts.wire_contract import Timeline, timeline

_WRITE = "9e5d1e47-5c13-43a0-8635-82adffc1386f"
_NOTIFY = "9e5d1e47-5c13-43a0-8635-82adffc2386f"
# Synthetic destination 0x12345678 and source 0x90abcdef from the JS vectors.
_HEADER = "037856341220efcdab9001"
_BASE = "0304030201200100000001"
_ENROLL = "isleep:enrollment"
_SPLIT = "isleep:type143_split"


def _frames(trace: Timeline, command: str) -> list[str]:
    return [
        op.payload.hex()
        for op in trace.operations
        if op.command == command and isinstance(op.kind, bool)
    ]


def test_model_requires_the_room_roster_strength_and_original_release() -> None:
    entry = {"product_type": 143, "kaidi_room_id": 10001}
    # Two actuators select a different role, even on the same product.
    assert build(Route("isleep", None, _SPLIT, {}, entry)) is None
    recipe = build(Route("isleep", None, "arbitrary", {}, {**entry, "kaidi_sofa_acu_no": 4}))
    assert recipe is not None
    bed = recipe.bed
    replies: list[tuple[str, str]] = []

    def notify(uuid: str, data: bytes) -> None:
        replies.append((uuid, data.hex()))

    def write(frame: str) -> None:
        bed.respond("write", _WRITE, bytes.fromhex(frame), 0, notify)

    with pytest.raises(ValueError, match="GATT"):
        write("0116011127000031313232")
    bed.respond("subscribe", _NOTIFY, b"", 0, notify)
    with pytest.raises(ValueError, match="selected room"):
        write("0116011027000031313232")
    write("0116011127000031313232")
    with pytest.raises(ValueError, match="ping"):
        write(_HEADER + "010000")
    write("03fffffffffeefcdab90")
    with pytest.raises(ValueError, match="stale mesh route"):
        write(_BASE + "010000")
    with pytest.raises(ValueError, match="Unknown ISleep 143"):
        write(_HEADER + "4f0000")
    write(_HEADER + "4d3200")
    with pytest.raises(ValueError, match="last strength"):
        write(_HEADER + "0a0000")
    write(_HEADER + "0a3200")
    with pytest.raises(ValueError, match="without its release"):
        bed.respond("before", "-", b"", 0, notify)
    with pytest.raises(ValueError, match="original axis and side"):
        write(_HEADER + "033200")
    write(_HEADER + "0c3200")
    bed.respond("before", "-", b"", 0, notify)
    assert replies == [
        (_NOTIFY, "021600"),
        (_NOTIFY, "010aefcdab90"),
        (_NOTIFY, "0300000000ffffeeddccbbaa78563412"),
    ]
    detail = "This bed model has no head control"
    assert bed.intended("head_up", "ValueError", detail, declared=False)
    assert bed.intended("head_up", "ValueError", detail, declared=True) is None
    assert bed.intended("head_up", "ValueError", "Other reason", declared=False) is None


@pytest.mark.parametrize("instant", [0, 1])
def test_original_axis_release_and_stop_all(instant: int) -> None:
    snapshot = wire_store.load(family="isleep")
    # E-JS-CONTROL. Opcode 01 lifts the whole upper body on UI2 and the back on UI4.
    for sid, header, down, release, stop_all in [
        ("isleep", _BASE, "02", "03", "030609"),
        (_ENROLL, _HEADER, "02", "03", "03067c8509"),
        (_SPLIT, _HEADER, "14", "15", "15181b"),
    ]:
        case = snapshot["scenarios"][sid]
        wire_store.require_full(case)
        commands = case["commands"]
        trace = timeline(case, snapshot["chars"], instant)
        assert case["info"]["time_controls"] == []
        assert not any(row[2] == "position" for row in trace.published)
        for time, trigger, kind, uuid, payload, *_ in trace.device:
            if kind != "notify":
                continue
            request = trace.operations[trigger - 1]
            assert uuid == _NOTIFY and time == request.at_ms + 7
            assert request.payload.startswith(
                {
                    "0203": b"\x01\x03",
                    "0216": b"\x01\x16",
                    "010a": b"\x01\x16",
                    "0300": b"\x03\xff\xff\xff\xff\xfe",
                }[payload[:4]]
            )
        writes: defaultdict[str, list[tuple[int, str]]] = defaultdict(list)
        for op in trace.operations:
            if op.kind == "notify":
                assert op.characteristic == _NOTIFY
            elif op.kind == "disconnect":
                assert op.command == "button:isleep_enroll"
            else:
                assert op.kind is True and op.characteristic == _WRITE
                writes[op.command].append(
                    (op.at_ms - commands[op.command]["at_ms"], op.payload.hex())
                )
        assert writes["stop_all"] == [
            (i * 7, f"{header}{code:02x}0000") for i, code in enumerate(bytes.fromhex(stop_all))
        ]
        if sid != _ENROLL:
            for name in [
                "button:isleep_enroll",
                "head_up",
                "head_down",
                "head_stop",
                "lumbar_up",
                "lumbar_down",
                "lumbar_stop",
            ]:
                assert commands[name]["intended"] and not writes[name]
        for end, duration in (("expire", 2000), ("stop", 1375)):
            name = f"lease:{end}"
            call = commands[name]["call"]
            assert (call["mode"], call["duration_ms"], call["renew_after_ms"]) == (
                "latched",
                1200,
                800,
            )
            # One cleanup for the interrupted gesture, then STOP releases
            # every rendered axis and the separate combined control.
            expected = [(0, header + down + "6400"), (duration, header + release + "6400")]
            if end == "stop":
                expected.extend(
                    (duration + 7 * i, f"{header}{code:02x}6400")
                    for i, code in enumerate(bytes.fromhex(stop_all), 1)
                )
            assert writes[name] == expected


@pytest.mark.parametrize("instant", [0, 1])
def test_fresh_room_rejoins_before_acknowledgment_and_separate_head(instant: int) -> None:
    snapshot = wire_store.load(family="isleep")
    case = snapshot["scenarios"][_ENROLL]
    trace = timeline(case, snapshot["chars"], instant)
    scanner = case["commands"]["connect"]["call"]["scanner"]
    assert scanner["manufacturer_data"] == {"65535": "ffffc0ff09000000000000444b0000840002"}
    # E-SESSION and the session-enroll, session-auth, session-ping and
    # added-device vectors. The acknowledgment belongs to the second link.
    assert [(op.at_ms, op.kind, op.payload.hex()) for op in trace.operations[:9]] == [
        (0, "notify", ""),
        (0, True, "0103112700003131323200000000"),
        (7, "disconnect", ""),
        (7, "notify", ""),
        (7, True, "0116011127000031313232"),
        (14, True, "03fffffffffeefcdab90"),
        (21, True, "037856341220efcdab9001450000"),
        (28, True, "037856341220efcdab90017a0000"),
        (1035, True, "037856341220efcdab90017c0000"),
    ]
    assert sum(op.payload.hex() == _HEADER + "450000" for op in trace.operations) == 1
    assert trace.device == [
        [7, 2, "notify", _NOTIFY, "020300", 0],
        [7, 3, "disconnect", "-", ""],
        [14, 5, "notify", _NOTIFY, "021600", 1],
        [14, 5, "notify", _NOTIFY, "010aefcdab90", 1],
        [21, 6, "notify", _NOTIFY, "0300000000ffffeeddccbbaa78563412", 1],
    ]
    assert [row for row in trace.published if row[2] == "diagnostic"] == [
        [7, 2, "diagnostic", "pending_enrollment_ack", True],
        [1042, 5, "diagnostic", "authenticated", True],
        [1042, 5, "diagnostic", "live_roster", True],
        [1042, 5, "diagnostic", "pending_enrollment_ack", False],
    ]
    assert _frames(trace, "back_up") == [_HEADER + "010000", _HEADER + "030000"]
    assert _frames(trace, "head_up")[-2:] == [_HEADER + "7a0000", _HEADER + "7c0000"]
    assert _frames(trace, "lumbar_up") == [_HEADER + "830000", _HEADER + "850000"]
    assert _frames(trace, "massage_foot_50") == [_HEADER + "4f3200"]
    assert _frames(trace, "massage_timer_45") == [_HEADER + "556400"]


@pytest.mark.parametrize("instant", [0, 1])
def test_split_side_intent_and_shared_packet_strength(instant: int) -> None:
    snapshot = wire_store.load(family="isleep")
    case = snapshot["scenarios"][_SPLIT]
    commands = case["commands"]
    trace = timeline(case, snapshot["chars"], instant)
    for name in ("isleep:foot_50", "isleep:timer_45"):
        assert commands[name]["intended"] and not _frames(trace, name)
    assert _frames(trace, "back_up") == [
        "0116011127000031313232",
        "03fffffffffeefcdab90",
        _HEADER + "130000",
        _HEADER + "150000",
    ]
    assert _frames(trace, "button:isleep_pattern_3") == [_HEADER + "736400"]
    assert _frames(trace, "isleep:repeat_pattern_3") == [_HEADER + "766400"]
    for minutes, code in [(10, "59"), (20, "5a"), (30, "5b")]:
        assert _frames(trace, f"massage_timer_{minutes}") == [_HEADER + code + "6400"]
    assert _frames(trace, "isleep:left_head_50") == [_HEADER + "4d3200"]
    assert _frames(trace, "isleep:left_raise") == [_HEADER + "013200", _HEADER + "033200"]
    assert _frames(trace, "isleep:right_raise") == [_HEADER + "0a3200", _HEADER + "0c3200"]
    assert _frames(trace, "isleep:right_timer_20") == [_HEADER + "573200"]
    assert _frames(trace, "isleep:right_timer_repeat") == [_HEADER + "783200"]
    assert _frames(trace, "isleep:both_flat") == [_HEADER + "1e3200"]
    # The strength byte follows the last slider across sides, while the UI
    # publishes each side separately and clears a mixed combined value.
    for key, field, values in [
        ("isleep:left_head_50", "massage_head_intensity", (50, 100, 0)),
        ("isleep:right_timer_20", "massage_timer", (30, 20, 0)),
        ("isleep:right_timer_repeat", "massage_timer", (30, 0, 0)),
    ]:
        time = commands[key]["at_ms"] + 7
        for side, value in zip(("left", "right", "both"), values, strict=True):
            assert [time, 3, "state", f"{field}_{side}", value] in trace.published


@pytest.mark.parametrize("instant", [0, 1])
def test_reconnect_keeps_intent_and_relearns_both_zero_addresses(instant: int) -> None:
    snapshot = wire_store.load(family="isleep")
    case = snapshot["scenarios"]["isleep"]
    commands = case["commands"]
    trace = timeline(case, snapshot["chars"], instant)
    assert _frames(trace, "back_up") == [
        "0116011027000031313232",
        "03fffffffffe01000000",
        _BASE + "010000",
        _BASE + "030000",
    ]
    assert _frames(trace, "isleep:head_50") == [_BASE + "4d3200"]
    assert _frames(trace, "fault:link_loss") == [_BASE + "5c3200"]
    fault = commands["fault:link_loss"]
    assert fault["intended"] and fault["elapsed_ms"] == 7
    lost = fault["at_ms"] + 3
    assert trace.device[3] == [lost, "before:fault:link_loss", "disconnect", "-", "", "link_loss"]
    reconnect = commands["reconnect:fault:link_loss"]
    start = reconnect["at_ms"]
    assert reconnect["handles"] == [[258, _WRITE], [259, _NOTIFY]]
    interrupted = next(
        i for i, op in enumerate(trace.operations, 1) if op.command == "fault:link_loss"
    )
    assert case["info"]["interrupted_writes"] == [[interrupted, start]]
    assert [start, 4, "state", "massage_head_intensity_both", 50] in trace.published
    assert [start, 4, "state", "massage_foot_intensity_both", 100] in trace.published
    assert [start, 4, "state", "massage_timer_both", 45] in trace.published
    # E-PARSERS maps own zero to broadcast. A zero node address in a live
    # roster is usable as a zero destination after the sentinel conversion.
    assert [row[4:] for row in trace.device[4:]] == [
        ["021600", 1],
        ["010a00000000", 1],
        ["0300000000ffffeeddccbbaa00000000", 1],
    ]
    assert _frames(trace, "after_reconnect:raise") == [
        "0116011027000031313232",
        "03fffffffffeffffffff",
        "030000000020ffffffff01013200",
        "030000000020ffffffff01033200",
    ]


async def test_replay_rejects_failed_assignment_stale_roster_and_changed_sender() -> None:
    snapshot = wire_store.load(family="isleep")
    cases = snapshot["scenarios"]
    ids = list(cases)
    assert not await wire_snapshot.replay(snapshot, ids, require_full=True)
    device = cases["isleep"]["info"]["device"]
    device[6][4] = device[2][4]
    cases[_ENROLL]["info"]["device"][0][4] = "020301"
    cases[_SPLIT]["info"]["device"][1][4] = "010a01000000"
    failures = await wire_snapshot.replay(snapshot, ids, require_full=True)
    assert failures["isleep"].startswith("command after_reconnect:raise write 2")
    assert "gaps" in failures[_ENROLL] and "button:isleep_enroll" in failures[_ENROLL]
    assert failures[_SPLIT].startswith("command back_up write 1")
