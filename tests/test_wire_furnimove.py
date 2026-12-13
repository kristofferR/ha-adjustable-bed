"""Independent FurniMove and Dunlopillo wire literals and session checks."""

from collections import defaultdict
from itertools import pairwise

import pytest

from scripts import wire_contract, wire_inputs, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.furnimove import _word, build

_WRITE = "62741525-52f9-8864-b1ab-3b3a8d65950b"
_FEEDBACK = "62741625-52f9-8864-b1ab-3b3a8d65950b"
_DOT_WRITE = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_RF_NAME = "92111422-72ab-4564-62ef-2a881286a6b0"
_DOT_AXES = {
    "90167": ("head", "feet"),
    "91983": ("head", "feet"),
    "93558": ("head", "feet"),
    "97450": ("back", "legs"),
    "97544": ("back", "legs"),
    "98035": ("head", "back"),
}


def _snapshot() -> dict:
    return wire_store.load(wire_store.SNAPSHOT_DIR / "furnimove.json")


def test_offline_vectors_refuse_an_invented_release_or_opposing_directions() -> None:
    scenario, layout = wire_inputs.case("dunlopillo_offline")
    recipe = build(
        Route(scenario.bed_type, None, "other-label", layout, {"furnimove_remote": "83126"})
    )
    assert recipe is not None

    def notify(uuid: str, data: bytes) -> None:
        pytest.fail(f"offline movement reported data on {uuid}: {data.hex()}")

    # A113 L06 and L07, the first two-motor fixture's opposite gestures.
    for at, value in ((0, "040200000005"), (100, "040200000005"), (500, "04020000000a")):
        assert recipe.bed.respond("write", _WRITE, bytes.fromhex(value), at, notify) == b""
    for value in ("040200000000", "040200000003"):
        with pytest.raises(ValueError, match="unmapped FurniMove key"):
            recipe.bed.respond("write", _WRITE, bytes.fromhex(value), 600, notify)

    # FurniMove 2.0.1 E08: P2 composed key 5 and the bitwise-complement sum.
    assert _word(bytes.fromhex("e5fe160000000501"), "rf") == 5
    with pytest.raises(ValueError, match="invalid rf frame"):
        _word(bytes.fromhex("e5fe160000000401"), "rf")


def test_dot_motion_requires_the_handsets_release() -> None:
    scenario, layout = wire_inputs.case("furnimove:dot:98035")
    recipe = build(Route(scenario.bed_type, None, "other-label", layout, scenario.entry_data))
    assert recipe is not None

    def notify(uuid: str, data: bytes) -> None:
        pytest.fail(f"DOT motion reported data on {uuid}: {data.hex()}")

    receiver = recipe.bed
    receiver.respond("write", _DOT_WRITE, bytes.fromhex("05020000000400"), 0, notify)
    receiver.respond("write", _DOT_WRITE, bytes.fromhex("05020000000400"), 100, notify)
    with pytest.raises(ValueError, match="without release"):
        receiver.respond("before", "-", b"", 200, notify)
    receiver.respond("write", _DOT_WRITE, bytes.fromhex("05020000000000"), 200, notify)
    receiver.respond("before", "-", b"", 201, notify)
    with pytest.raises(ValueError, match="unmapped FurniMove key"):
        receiver.respond("write", _DOT_WRITE, bytes.fromhex("0502deadbeef00"), 300, notify)


@pytest.mark.parametrize("instant", (0, 1))
def test_every_renewable_route_has_expiry_and_stop(instant: int) -> None:
    snapshot = _snapshot()
    for sid, case in snapshot["scenarios"].items():
        info, base = case["info"], case["commands"]
        if wire_contract.verified_selection_refusal(case):
            assert not base and not info["device"] and not info["published"]
            continue
        rows = {**base, **(info["second"]["commands"] if instant else {})}
        wire = wire_contract.timeline(case, snapshot["chars"], instant)
        setup = info["setup"]
        props = setup["gatt"]["properties"]
        handset = setup["entry_data"].get("furnimove_remote", "00000")
        dot = _DOT_WRITE in props
        rf = _RF_NAME in props and sid != "furnimove:css_after_rf"
        writer = _DOT_WRITE if dot else _WRITE
        response = "write" in props[writer]
        moves: dict[str, list[wire_contract.Operation]] = defaultdict(list)
        for op in wire.operations:
            if type(op.kind) is bool and op.characteristic == writer:
                assert op.kind is response
                moves[op.command].append(op)
        assert info["receiver"] == "model"
        assert info["time_controls"] == []
        assert not any(event[2] == "position" for event in wire.published)

        if dot:
            assert moves["connect"][0].payload == b"\x00\xb0"
            assert moves["connect"][0].at_ms == 400
            assert moves["lights_toggle"][-1].payload == b"\x00\xb0"
            assert [event for event in wire.device if event[2] == "notify"] == []
            for name in ("lights_on", "lights_off"):
                assert rows[name]["status"] == "error"
                assert "not known yet" in rows[name]["detail"] and "intended" not in rows[name]
            first, second = _DOT_AXES[handset]
            if first != "back":
                assert rows["move_back_legs_up"]["intended"].endswith(
                    f"{first} and {second} for simultaneous movement"
                )
                actual = rows["motion:actual_axes"]
                assert actual["call"]["args"] == [first, True, second, True]
                assert moves["motion:actual_axes"][0].payload.hex() == "05020000000500"

        for ending, end_ms, count in (("expire", 2000, 20), ("stop", 1375, 14)):
            name = f"lease:{ending}"
            lease = rows[name]
            assert lease["ended_ms"] == end_ms
            assert lease["before_release"] == count
            assert lease["call"]["renew_after_ms"] == 800
            assert lease["call"]["mode"] == "stream"
            times = [op.at_ms - lease["at_ms"] for op in moves[name]]
            payloads = [op.payload.hex() for op in moves[name]]
            move = (
                ("05020000000800" if handset == "98035" else "05020000000200")
                if dot
                else ("e5fe160000000204" if rf else "040200000002")
            )
            assert payloads[:count] == [move] * count
            assert times[0] == 0 and times[count - 1] < end_ms
            assert all(99 <= right - left <= 101 for left, right in pairwise(times[:count]))
            if dot:
                assert payloads[count:] == ["05020000000000"]
                assert times[count:] == [end_ms]
            elif handset == "83126":
                assert payloads[count:] == ["040200000000"] * 2
                assert times[count] == end_ms
                assert 199 <= times[-1] - times[count] <= 201
            else:
                assert len(times) == count  # 00000 ends refresh without a release frame.


@pytest.mark.parametrize("instant", (0, 1))
def test_css_discovery_order_changes_both_motor_framing_and_label_target(instant: int) -> None:
    snapshot = _snapshot()
    css = "90311725-25fa-3346-12ef-3cfb7a2556ac"
    gap = "00002a00-0000-1000-8000-00805f9b34fb"
    for route, label, move in (
        ("css_after_rf", gap, "040200000002"),
        ("rf_after_css", _RF_NAME, "e5fe160000000204"),
    ):
        case = snapshot["scenarios"]["furnimove:" + route]
        wire = wire_contract.timeline(case, snapshot["chars"], instant)
        assert [op.characteristic for op in wire.operations if op.kind == "notify"] == [
            _FEEDBACK,
            css,
        ]
        rename = [op for op in wire.operations if op.command == "rename_device"]
        assert [(op.characteristic, op.payload) for op in rename] == [(label, b"Bed")]
        assert (
            next(op.payload.hex() for op in wire.operations if op.command == "lease:stop") == move
        )


@pytest.mark.parametrize("instant", (0, 1))
def test_dunlopillo_ignores_short_status_then_publishes_the_complete_read(instant: int) -> None:
    snapshot = _snapshot()
    case = snapshot["scenarios"]["dunlopillo_offline:short_status"]
    wire = wire_contract.timeline(case, snapshot["chars"], instant)
    short, valid = [row for row in wire.device if row[3] == _FEEDBACK]
    assert short[4] == valid[4][:-2] == "090b00020000000200"
    assert valid[4] == "090b0002000000020000"
    lights = [
        (r[0], r[4]) for r in wire.published if r[3] == "under_bed_lights_on" and r[4] is not None
    ]
    assert lights == [(valid[0], True)]


@pytest.mark.parametrize("instant", (0, 1))
def test_dunlopillo_cu170_reports_gate_motion(instant: int) -> None:
    snapshot = _snapshot()
    case = snapshot["scenarios"]["dunlopillo_offline:props_write"]
    wire = wire_contract.timeline(case, snapshot["chars"], instant)
    locked = [event for event in wire.device if event[4] == "090b0000021400000204"]
    assert len(locked) == 1 and locked[0][2:4] == ["value", _FEEDBACK]
    # A113 E14: byte 9 = 04 suppresses Sync while child lock changes.
    index = wire.device.index(locked[0]) + 1
    observed = [(event[3], event[4]) for event in wire.published if event[1] == index]
    assert ("furnimove_child_lock", True) in observed
    assert all(name != "furnimove_sync" or value is None for name, value in observed)
    assert case["commands"]["motion:locked"]["error"] == "ServiceValidationError"
    assert case["commands"]["motion:locked"]["intended"]
    assert [op for op in wire.operations if op.command == "motion:locked"] == []
    assert [op.payload.hex() for op in wire.operations if op.command == "motion:unlocked"] == [
        "040200000001",
    ] * 10


@pytest.mark.parametrize("instant", (0, 1))
def test_catalog_83126_functions_and_massage(instant: int) -> None:
    snapshot = _snapshot()
    case = snapshot["scenarios"]["furnimove:83126"]
    wire = wire_contract.timeline(case, snapshot["chars"], instant)
    writes: dict[str, list[str]] = defaultdict(list)
    for operation in wire.operations:
        if operation.characteristic == _WRITE and operation.kind is True:
            writes[operation.command].append(operation.payload.hex())
    # Independent backend 83126 rows, not the production controller's codec.
    assert set(writes["child_lock_toggle"]) == {"040208000000", "040200000000"}
    assert set(writes["lease:setup"]) == set(writes["child_lock_toggle"])
    assert set(writes["sync_positions"]) == {"040200000100", "040200000000"}
    assert set(writes["state:sync_clear"]) == set(writes["sync_positions"])
    assert set(writes["state:unlock"]) == set(writes["child_lock_toggle"])
    assert writes["furnimove_massage_program_1"] == ["040220000000", "040200000000"]
    assert writes["massage:decrease_active_foot"] == ["040201000000", "040200000000"] * 4
    assert set(writes["memory_program_1"]) == {"040200010000", "040200001000"}
    assert writes["memory_program_1"][-1] == "040200001000"
    for feature in ("sync", "ubl"):
        assert [event[4] for event in wire.published if event[3] == f"furnimove_{feature}"] == [
            False,
            True,
            False,
        ]
    lock = [(at, value) for at, _, _, key, value in wire.published if key == "furnimove_child_lock"]
    assert [value for _, value in lock] == [False, True, False, True, False]
    # Unlike the CU170 case, the controller issues movement while reporting
    # lock on this route. Both leases run after explicitly clearing it.
    motion = next(op for op in wire.operations if op.command == "move_back_legs_up")
    assert motion.payload.hex() == "040200000005"
    assert lock[1][0] < motion.at_ms < lock[2][0]
    for name in ("lease:expire", "lease:stop"):
        assert all(
            lock[2][0] < op.at_ms < lock[3][0] for op in wire.operations if op.command == name
        )
    assert [event[4] for event in wire.device if event[2:4] == ["value", _FEEDBACK]] == [
        "090b0000000000000000",
        "090b0400000004000000",
        "090b1000000010000000",
    ]
    assert [event[4] for event in wire.device if event[2] == "notify"] == [
        "090b0002000000020000",
        "090b0000000000000000",  # Light on and off
        "090b0400000004000000",
        "090b1400000014000000",  # Lock and then Sync
        "090b1000000010000000",
        "090b0000000000000000",  # Clear lock, then Sync
        "090b0400000004000000",
        "090b0000000000000000",  # Toggle the lock independently
    ]
