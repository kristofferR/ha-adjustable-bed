"""Check the receiver with independent FSM Relax 1.9 and Caresse 1.3 vectors."""

from collections import defaultdict

import pytest

from scripts import wire_contract, wire_inputs, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.fsm_relax import _body, _frame, build

_FFE1 = "0000ffe1-0000-1000-8000-00805f9b34fb"


@pytest.mark.parametrize(
    ("body", "sequence", "frame"),
    [
        # FSM Relax accepted repair-001 V003, V004, V005, V008 and V033.
        ("0200000003", 2, "ddb4b0bf6c3e4f750270"),
        ("0300000000", 3, "ddf3b6e1dd55b83ffe8e"),
        ("0500000000", 4, "dd054d35081d1f1310cb"),
        ("1200000000", 7, "dd5f7afa96da2202c70b"),
        ("ff00000000", 32, "dd1ccd6b601a4af101e7"),
        # Caresse V-tx-02, V-tx-80, V-tx-41-signed and V-rx-05.
        ("0200000003", 0, "dd8fd94cb634c825cd35"),
        ("8001000000", 255, "ddb196691f4270cd96c1"),
        ("41ffffff24", 259, "dd3bcbe737a43cedbd8b"),
        ("0500000000", 37, "dd6f6ff906b1a73ac612"),
    ],
)
def test_frozen_frame(body: str, sequence: int, frame: str) -> None:
    assert _frame(bytes.fromhex(body), sequence) == bytes.fromhex(frame)
    assert _body(bytes.fromhex(frame)) == bytes.fromhex(body)


def test_recall_release_stops_travel_and_wrong_keyboard_release_is_rejected() -> None:
    scenario, layout = wire_inputs.case("fsm_relax")
    recipe = build(Route("fsm_relax", None, "renamed", layout, scenario.entry_data))
    assert recipe is not None
    receiver = recipe.bed
    reports: list[bytes] = []

    def notify(uuid: str, data: bytes) -> None:
        assert uuid == _FFE1
        reports.append(_body(data))

    def write(at: int, frame: str) -> None:
        assert receiver.respond("write", _FFE1, bytes.fromhex(frame), at, notify) == b""

    receiver.respond("subscribe", _FFE1, b"", 0, notify)
    assert not reports
    with pytest.raises(ValueError, match="fresh capability query required"):
        write(0, "dd5f7afa96da2202c70b")  # V008 primary up
    write(0, "ddb4b0bf6c3e4f750270")  # V003 capability query
    write(60, "dd5f7afa96da2202c70b")
    with pytest.raises(ValueError, match="unexpected keyboard body 8000000000"):
        write(90, _frame(bytes.fromhex("8000000000"), 8).hex())
    write(120, "dd1ccd6b601a4af101e7")  # V033 stops after 60 ms
    write(121, "dd9acfa5bb77b9189785")  # V006 query axis 1
    assert reports[-1] == bytes.fromhex("100000006c")

    write(180, "dd7d1ea96bfe1e275322")  # V007 axis 1 target zero
    write(210, "ddf3b6e1dd55b83ffe8e")  # V004 cancels before reaching the target
    write(500, "dd9acfa5bb77b9189785")
    assert reports[-1] == bytes.fromhex("100000004e")
    assert len(reports) == 3
    with pytest.raises(ValueError, match="invalid DD envelope"):
        write(501, "dd9acfa5bb77b9189784")


@pytest.mark.parametrize("instant", (0, 1))
def test_capture_programs_replays_and_reads_back_memory(instant: int) -> None:
    snapshot = wire_store.load(wire_store.SNAPSHOT_DIR / "fsm_relax.json")

    for sid, case in snapshot["scenarios"].items():
        info = case["info"]
        wire = wire_contract.timeline(case, snapshot["chars"], instant)
        rows = {**case["commands"], **(info["second"]["commands"] if instant else {})}
        caresse = info["bed_type"] == "caresse_limoss"
        assert info["receiver"] == "model"
        assert not info.get("gaps") and not info.get("connect_error")
        assert info["time_controls"] == []

        writes: dict[str, list[tuple[int, bytes]]] = defaultdict(list)
        for op in wire.operations:
            assert op.characteristic == _FFE1
            if op.kind != "notify":
                assert op.kind is False
                writes[op.command].append((op.at_ms - rows[op.command]["at_ms"], _body(op.payload)))

        assert writes["connect"] == [
            (0, bytes.fromhex("0200000003")),
            (127, bytes.fromhex("0000000003")),
            (254, bytes.fromhex("0100000003")),
        ]
        assert writes["calibrate"] == [(0, bytes.fromhex("0500000000"))]
        calibration_replies = [event[4] for event in wire.device
                               if _body(bytes.fromhex(event[4]))[0] == 5]
        if caresse:
            assert calibration_replies == ["dd6f6ff906b1a73ac612"] * 2
            assert writes["button:caresse_calibrate"] == writes["calibrate"]
        else:
            assert not calibration_replies
            assert rows["memory_recall_1"]["detail"] == "Save this memory position before recalling it"
            assert rows["memory_recall_1"]["intended"]
            assert not writes["memory_recall_1"]

        release = bytes((0x80 if caresse else 0xFF, 0, 0, 0, 0))
        for ending, deadline, count in (("expire", 2000, 33), ("stop", 1375, 22)):
            name = f"lease:{ending}"
            lease = rows[name]
            assert lease["ended_ms"] == deadline
            assert lease["before_release"] == count
            assert lease["call"]["renew_after_ms"] == 750
            assert lease["call"]["move"]["args"] == ["back_up" if caresse else "command_12", 30000]
            assert writes[name][:count] == [(60 * n, bytes.fromhex("1200000000"))
                                            for n in range(1, count + 1)]
            released_at = 2100 if ending == "expire" else 1435
            releases = [(released_at + 60 * n, release) for n in range(5)]
            if ending == "stop":
                releases.extend((1742 + 60 * n, release) for n in range(5))
            assert writes[name][count:] == releases

        positions: dict[str, list[int]] = defaultdict(list)
        for _, events, kind, key, value in wire.published:
            if kind == "state" and key.endswith("_raw"):
                trigger = wire.device[events - 1][1]
                positions[wire.operations[trigger - 1].command].append(value)
        original = [48, 96 if caresse else -96, 144, 192]
        assert positions["memory_program_1"] == positions["memory:readback"] == original
        assert positions["memory:sample_after_hold"] == [3463, *original[1:]]
        assert writes["memory:restore_after_hold"] == [
            (axis * 60, bytes((axis * 16 + 1,)) + target.to_bytes(4, "big", signed=True))
            for axis, target in enumerate(original, 1)
        ] + [(4560 + 60 * n, bytes.fromhex("0300000000")) for n in range(5)]

        if sid == "caresse_limoss:bed_accessories":
            assert writes["accessories:off"] == [
                (60 * n, bytes.fromhex("7100000000")) for n in range(1, 11)
            ] + [(667 + 60 * n, bytes.fromhex("6600000000")) for n in range(10)]
        else:
            assert not writes["accessories:off"]
