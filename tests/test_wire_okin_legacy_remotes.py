"""Froli (A108) and RÖWA (A109) handset vectors and receiver feedback."""

import asyncio
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.okin_legacy_remotes import LegacyRemote, build

TX = "62741525-52f9-8864-b1ab-3b3a8d65950b"
LED = "62741625-52f9-8864-b1ab-3b3a8d65950b"
AUX_RX = "90311725-25fa-3346-12ef-3cfb7a2556ac"
AUX_TX = "90311625-25fa-3346-12ef-3cfb7a2556ac"
# Signed bit order differs by app, even for handsets with the same number of axes.
MOTORS = (
    ("e5fe160000000105", "040200000001"),
    ("e5fe160000000204", "040200000002"),
    ("e5fe160000000402", "040200000004"),
    ("e5fe1600000008fe", "040200000008"),
    ("e5fe1600000010f6", "040200000010"),
    ("e5fe1600000020e6", "040200000020"),
    ("e5fe1600000040c6", "040200000040"),
    ("e5fe160000008086", "040200000080"),
)
NEUTRAL = ("e5fe160000000006", "040200000000")
SLOTS = (
    ("e5fe1600001000f6", "040200001000"),
    ("e5fe1600002000e6", "040200002000"),
    ("e5fe1600004000c6", "040200004000"),
    ("e5fe160000800086", "040200008000"),
)
STORE = ("e5fe160001000005", "040200010000")
FROLI = {
    "auxiliary_memory_3": ("e5fe1600003000d6", "040200003000"),
    "toggle_sync": ("e5fe160000010005", "040200000100"),
    "toggle_outlet": ("e5fe160000020004", "040200000200"),
    "toggle_child_lock": ("e5fe1608000000fe", "040208000000"),
    "massage_mode_1": ("e5fe1620000000e6", "040220000000"),
    "massage_mode_2": ("e5fe1640000000c6", "040240000000"),
    "massage_mode_3": ("e5fe168000000086", "040280000000"),
    "massage_off": ("e5fe160000040002", "040200000400"),
    "head_massage": ("e5fe1600080000fe", "040200080000"),
    "foot_massage": ("e5fe1600100000f6", "040200100000"),
}


def test_marker_outside_control_and_incomplete_tap() -> None:
    case, layout = wire_inputs.case("roewa_legacy:hs2:r1_aux")
    control, aux = layout["services"].values()
    aux.append(control.pop())
    route = Route(case.bed_type, case.protocol_variant, case.id, layout, case.entry_data)
    layout["properties"]["*"] = ["write"]
    layout["properties"][AUX_TX] = []
    assert build(route) is None
    del layout["properties"][AUX_TX]
    recipe = build(route)
    assert recipe
    bed, notify = recipe.bed, Mock()
    with pytest.raises(ValueError, match="auxiliary"):
        bed.respond("subscribe", LED, b"", 0, notify)
    bed.respond("subscribe", AUX_RX, b"", 0, notify)
    bed.respond("write", AUX_TX, b"\x01\x02", 7, notify)
    bed.respond("subscribe", LED, b"", 7, notify)
    for invalid in ("040200000004", "e5fe160000000403"):
        with pytest.raises(ValueError, match="frame"):
            bed.respond("write", TX, bytes.fromhex(invalid), 14, notify)
    with pytest.raises(ValueError, match="key"):
        bed.respond("write", TX, bytes.fromhex("e5fe160000000105"), 14, notify)
    bed.respond("write", TX, bytes.fromhex("e5fe160000000402"), 14, notify)
    for i in range(11):
        bed.respond("write", TX, bytes.fromhex(NEUTRAL[0]), 104 + 90 * i, notify)
    with pytest.raises(ValueError, match="release"):
        bed.respond("before", "-", b"", 1050, notify)
    bed.respond("write", TX, bytes.fromhex(NEUTRAL[0]), 1094, notify)
    bed.respond("before", "-", b"", 1100, notify)
    assert (
        bed.intended("memory_program_1", "ServiceValidationError", "different", declared=False)
        is None
    )


def test_froli_save_requires_a_complete_arm_and_the_same_slot() -> None:
    bed, notify = LegacyRemote("four_axes", True, False), Mock()
    bed.respond("subscribe", LED, b"", 0, notify)
    for i in range(8):
        bed.respond("write", TX, bytes.fromhex(STORE[1]), 7 + 90 * i, notify)
    with pytest.raises(ValueError, match="arm"):
        bed.respond("write", TX, bytes.fromhex(SLOTS[0][1]), 727, notify)
    bed.respond("write", TX, bytes.fromhex(STORE[1]), 727, notify)
    bed.respond("write", TX, bytes.fromhex(SLOTS[0][1]), 817, notify)
    with pytest.raises(ValueError, match="slot"):
        bed.respond("write", TX, bytes.fromhex(SLOTS[1][1]), 907, notify)
    with pytest.raises(ValueError, match="save"):
        bed.respond("before", "-", b"", 910, notify)
    assert (
        bed.intended(
            "memory_program_1",
            "ServiceValidationError",
            "Contract Test Bed does not support Save memory.",
            declared=False,
        )
        is None
    )


@pytest.mark.parametrize("instant", (0, 1))
@pytest.mark.parametrize(
    ("sid", "rev", "count"),
    [
        ("froli_remote", 0, 4),
        ("froli_remote:four_axes:r1", 1, 4),
        ("roewa_legacy", 0, 2),
        ("roewa_legacy:hs2:r1_aux", 1, 2),
        ("roewa_legacy:hs3:r0", 0, 3),
        ("roewa_legacy:hs3:r1_aux", 1, 3),
        ("roewa_legacy:hs4:r0", 0, 4),
        ("roewa_legacy:hs4:r1_aux", 1, 4),
    ],
)
def test_handset_timing_and_feedback(sid: str, rev: int, count: int, instant: int) -> None:
    data = wire_store.load(family="okin_legacy_remotes")
    case = data["scenarios"][sid]
    info = case["info"]
    overlay = info["second"] if instant else {}
    rows = dict(wire_contract.ordered(case["commands"], overlay.get("commands", {})))
    trace = wire_contract.timeline(case, data["chars"], instant)
    assert not info["time_controls"]
    assert not overlay.get("interrupted_writes", info.get("interrupted_writes"))
    froli = sid.startswith("froli")
    aux = not froli and rev == 1
    startup = [(AUX_RX, "notify", b""), (AUX_TX, False, b"\x01\x02")] if aux else []
    startup.append((LED, "notify", b""))
    for name in ("connect", "reconnect:fault:link_loss"):
        assert [op[2:] for op in trace.operations if op.command == name] == startup
    assert all(
        op.characteristic == TX and op.kind is bool(rev)
        for op in trace.operations
        if op.command not in {"connect", "reconnect:fault:link_loss"}
    )

    def frames(command: str) -> list[tuple[int, str]]:
        return [
            (op.at_ms - rows[command]["at_ms"], op.payload.hex())
            for op in trace.operations
            if op.command == command
        ]

    def key(frame: str, duration: int = 90) -> list[tuple[int, str]]:
        tail = 12 if duration == 90 else 11
        return [(t, frame) for t in range(0, duration, 90)] + [
            (duration + i * 90, NEUTRAL[rev]) for i in range(tail)
        ]

    rejects = {"preset_flat"}
    axes = ("back", "legs", "head", "feet") if froli else ("head", "back", "legs", "feet")
    for i, axis in enumerate(axes):
        for offset, direction in enumerate(("up", "down")):
            name = f"{axis}_{direction}"
            if (axis == "head" and count < 4) or (axis == "feet" and count < 3):
                rejects.add(name)
                continue
            frame = MOTORS[2 * i + offset][rev]
            assert frames(name) == key(frame)
            assert frames(f"hold_{name}") == key(frame, 1000)
    all_down = ("e5fe16000000aa5c", "0402000000aa")[rev]
    assert frames("button:all_down") == key(all_down)
    assert frames("hold_all_down") == key(all_down, 1000)
    assert frames("lights_toggle") == key(("e5fe160002000004", "040200020000")[rev])
    for slot, pair in enumerate(SLOTS[:3] if froli else SLOTS, 1):
        for action in ("memory_recall", "recall_memory", "hold_memory"):
            assert frames(f"{action}_{slot}") == key(pair[rev], 1000)
        if froli:
            save = [STORE[rev]] * 9 + [pair[rev]] * 5
            expected = [(i * 90, payload) for i, payload in enumerate(save)]
            assert frames(f"memory_program_{slot}") == expected
            assert frames(f"button:program_memory_{slot}") == expected
            if slot == 1:
                assert frames("probe:unlocked_save") == expected
        else:
            rejects.add(f"memory_program_{slot}")
    if froli:
        rejects.add("probe:locked_save")
        for name, pair in FROLI.items():
            assert frames(f"button:{name}") == key(pair[rev])
        assert frames("probe:unlock") == key(FROLI["toggle_child_lock"][rev])
        assert frames("probe:reconnected_light") == frames("lights_toggle")
        _assert_froli(trace)
    else:
        assert frames("button:memory_store") == key(STORE[rev])
        _assert_roewa(trace, rev, aux)
    assert {
        name for name, row in rows.items() if row.get("intended") and not frames(name)
    } == rejects

    back = 0 if froli else 2
    for end, limit in (("expire", 2000), ("stop", 1375)):
        row = rows[f"lease:{end}"]
        assert row["call"]["renew_after_ms"] == 800 and row["ended_ms"] == limit
        assert row["before_release"] == len(range(0, limit, 90))
        assert frames(f"lease:{end}") == key(MOTORS[back][rev], limit)
    fault = rows["fault:link_loss"]
    assert fault["intended"] and fault["error"] == "BedNotConnectedError"
    assert fault["elapsed_ms"] == 180
    assert frames("fault:link_loss") == [(t, MOTORS[back + 1][rev]) for t in (0, 90)]
    assert [
        fault["at_ms"] + 135,
        "before:fault:link_loss",
        "disconnect",
        "-",
        "",
        "link_loss",
    ] in trace.device
    assert rows["reconnect:fault:link_loss"]["call"]["first_handle"] == 257
    assert frames("probe:reconnected") == key(MOTORS[back + 2][rev], 200)


def _assert_froli(trace: wire_contract.Timeline) -> None:
    # Even R1 transmits legacy LED records. Full reports retain the outlet bit.
    expected = [
        ("lights_toggle", "00020000"),
        ("button:toggle_sync", "10020000"),
        ("button:toggle_outlet", "10020200"),
        ("button:toggle_child_lock", "14020200"),
        ("button:massage_mode_1", "34020200"),
        ("button:massage_mode_2", "54020200"),
        ("button:massage_mode_3", "1c020200"),
        ("button:massage_off", "14020200"),
        ("button:head_massage", "140a0200"),
        ("button:foot_massage", "141a0200"),
        ("probe:unlock", "101a0200"),
        ("probe:reconnected_light", "00020000"),
    ]
    events = [(i, row) for i, row in enumerate(trace.device, 1) if row[2] == "notify"]
    assert [events[i][1][4] for i in (0, 1, 3, -2)] == [
        "e5fe060002000014",
        "e5fe081000000004",
        "e5fe060400000012",
        "e5fe070400000011",
    ]
    for (i, event), (command, flags), state in zip(events, expected, trace.published, strict=True):
        op = trace.operations[event[1] - 1]
        assert op.command == command and event[0] == op.at_ms + 7
        assert event[3] == LED and event[5] == int(command == "probe:reconnected_light")
        assert state == [event[0], i, "diagnostic", "led_flags", flags]


def _assert_roewa(trace: wire_contract.Timeline, rev: int, aux: bool) -> None:
    expected = {"lights_toggle": "00021013", "button:memory_store": "00038013"}
    for action in ("memory_recall", "recall_memory", "hold_memory"):
        for slot, mask in enumerate(("00021013", "00022013", "00024013", "00028013"), 1):
            expected[f"{action}_{slot}"] = mask
    expected["memory_recall_1"] = "00001013"  # The light has not been toggled yet.
    startup = [["status", 165], ["led_flags", "00000013"]]
    if aux:
        startup.append(["auxiliary_range", -40])
    subscribed = []
    for index, event in enumerate(trace.device, 1):
        if event[2] != "notify":
            continue
        op = trace.operations[event[1] - 1]
        if event[3] == AUX_RX:
            assert aux and op.characteristic == AUX_TX and op.payload == b"\x01\x02"
            assert event[0] == op.at_ms + 7 and event[4] == "0103d8"
            continue
        assert event[3] == LED
        diagnostics = [p[3:] for p in trace.published if p[1] == index]
        if op.kind == "notify":
            assert (
                event[0] == op.at_ms and event[4] == ("e6fe0b00330013a525", "050b00330013a5")[rev]
            )
            subscribed.append(op.command)
            assert diagnostics == startup
        else:
            assert event[0] == op.at_ms + 7 and op.characteristic == TX
            assert diagnostics == [["led_flags", expected.pop(op.command)]]
    assert subscribed == ["connect", "reconnect:fault:link_loss"]
    assert not expected


@pytest.mark.parametrize("sid", ["froli_remote:four_axes:r1", "roewa_legacy:hs3:r1_aux"])
def test_replay_detects_stale_led_or_range_report(sid: str) -> None:
    data = wire_store.load(family="okin_legacy_remotes")
    events = data["scenarios"][sid]["info"]["device"]
    with asyncio.Runner(debug=False) as runner:
        assert not runner.run(wire_snapshot.replay(data, [sid]))
        if sid.startswith("froli"):
            events[1][4] = events[0][4]
        else:
            assert events[-2][3] == AUX_RX
            events[-2][4] = "0103d9"
        assert "published" in runner.run(wire_snapshot.replay(data, [sid]))[sid]
