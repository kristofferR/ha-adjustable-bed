"""Hästens remote 2.0 (200), both encoders, handset LEDs and partial release."""

import asyncio
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.hastens import Hastens, build

TX = "62741525-52f9-8864-b1ab-3b3a8d65950b"
RX = "62741625-52f9-8864-b1ab-3b3a8d65950b"
MODEL = "00002a24-0000-1000-8000-00805f9b34fb"
# A128 isolated keys. The overlap also exercises press-second-key and release-one-still-held.
KEYS = {
    "back_up": ("e5fe160000000105", "040200000001"),
    "back_down": ("e5fe160000000204", "040200000002"),
    "legs_up": ("e5fe160000000402", "040200000004"),
    "legs_down": ("e5fe1600000008fe", "040200000008"),
    "combined_up": ("e5fe160000000501", "040200000005"),
    "combined_down": ("e5fe160000000afc", "04020000000a"),
    "memory_recall_1": ("e5fe1600001000f6", "040200001000"),
    "memory_recall_2": ("e5fe1600002000e6", "040200002000"),
    "memory_recall_3": ("e5fe1600004000c6", "040200004000"),
    "memory_recall_4": ("e5fe160000800086", "040200008000"),
    "button:save_position": ("e5fe160001000005", "040200010000"),
    "stop": ("e5fe160000000006", "040200000000"),
}


def test_marker_is_service_scoped_and_neutral_cannot_be_skipped() -> None:
    case, layout = wire_inputs.case("hastens:he150:p2")
    control, info = layout["services"].values()
    info.append(control.pop())
    route = Route(case.bed_type, case.protocol_variant, case.id, layout, case.entry_data)
    layout["properties"]["*"] = ["write"]
    layout["properties"][TX] = []
    assert build(route) is None
    del layout["properties"][TX]
    recipe = build(route)
    assert recipe
    bed, notify = recipe.bed, Mock()
    assert bed.respond("read", MODEL, b"", 0, notify) == b"HE150"
    bed.respond("subscribe", RX, b"", 0, notify)
    for frame in ("040200000001", "e5fe160000000104"):
        with pytest.raises(ValueError, match="frame"):
            bed.respond("write", TX, bytes.fromhex(frame), 7, notify)
    bed.respond("write", TX, bytes.fromhex(KEYS["back_up"][0]), 7, notify)
    with pytest.raises(ValueError, match="release"):
        bed.respond("before", "-", b"", 100, notify)
    with pytest.raises(ValueError, match="release"):
        bed.respond("write", TX, bytes.fromhex(KEYS["back_down"][0]), 104, notify)
    for tick in range(11):
        bed.respond("write", TX, bytes.fromhex(KEYS["stop"][0]), 104 + 97 * tick, notify)
    bed.respond("before", "-", b"", 1100, notify)
    assert (
        bed.intended(
            "memory_recall_1",
            "ServiceValidationError",
            "Contract Test Bed does not support Memory position.",
            declared=False,
        )
        is None
    )


def test_rf_eco_requires_the_model_read_but_has_no_memory_keys() -> None:
    bed, notify = Hastens("RF eco BT", True), Mock()
    with pytest.raises(ValueError, match="model"):
        bed.respond("write", TX, bytes.fromhex("040200000001"), 7, notify)
    assert bed.respond("read", MODEL, b"", 10, notify) == b"RF eco BT"
    for frame in ("040200001000", "040200010000"):
        with pytest.raises(ValueError, match="handset"):
            bed.respond("write", TX, bytes.fromhex(frame), 17, notify)
    assert (
        bed.intended("memory_program_1", "ServiceValidationError", "different", declared=False)
        is None
    )


@pytest.mark.parametrize("instant", (0, 1))
@pytest.mark.parametrize(
    ("sid", "model", "rev", "response"),
    [
        ("hastens", "HE150", 0, True),
        ("hastens:he150:p2", "HE150", 1, False),
        ("hastens:rf-eco-bt:p2", "RF eco BT", 1, False),
    ],
)
def test_model_mask_changes_and_release(
    sid: str, model: str, rev: int, response: bool, instant: int
) -> None:
    data = wire_store.load(family="hastens")
    case = data["scenarios"][sid]
    info = case["info"]
    overlay = info["second"] if instant else {}
    rows = dict(wire_contract.ordered(case["commands"], overlay.get("commands", {})))
    trace = wire_contract.timeline(case, data["chars"], instant)
    assert not info["time_controls"]
    assert not overlay.get("interrupted_writes", info.get("interrupted_writes"))
    setup = [(MODEL, "read", b"")]
    if model == "HE150":
        setup.append((RX, "notify", b""))
    for name in ("connect", "reconnect:fault:link_loss"):
        assert [op[2:] for op in trace.operations if op.command == name] == setup
    assert [r[4] for r in trace.device if r[2] == "value"] == [model.encode().hex()] * 2
    assert all(
        op.characteristic == TX and op.kind is response
        for op in trace.operations
        if op.command not in {"connect", "reconnect:fault:link_loss"}
    )
    keys = {name: pair[rev] for name, pair in KEYS.items()}

    def frames(command: str) -> list[tuple[int, str]]:
        return [
            (op.at_ms - rows[command]["at_ms"], op.payload.hex())
            for op in trace.operations
            if op.command == command
        ]

    def release(at: int) -> list[tuple[int, str]]:
        return [(at + i * 97, keys["stop"]) for i in range(11)]

    for direction in (
        "back_up",
        "back_down",
        "legs_up",
        "legs_down",
        "combined_up",
        "combined_down",
    ):
        assert frames(f"hold_{direction}") == [
            (i * 97, keys[direction]) for i in range(11)
        ] + release(1000)
    assert frames("overlap:back_and_legs") == [
        (0, keys["back_up"]),
        (90, keys["back_up"]),
        (120, keys["combined_up"]),
        (210, keys["combined_up"]),
        *((t, keys["legs_up"]) for t in (300, 307, 397, 487)),
        *release(520),
    ]
    for end, limit, first_zero in (("expire", 2000, 2037), ("stop", 1375, 1375)):
        row = rows[f"lease:{end}"]
        assert row["call"]["renew_after_ms"] == 800 and row["ended_ms"] == limit
        hold = [(t, keys["back_up"]) for t in range(0, limit, 97)]
        assert row["before_release"] == len(hold)
        assert frames(f"lease:{end}") == hold + release(first_zero)
    fault = rows["fault:link_loss"]
    assert fault["intended"] and fault["error"] == "BedNotConnectedError"
    assert fault["elapsed_ms"] == 194
    assert frames("fault:link_loss") == [(0, keys["back_down"]), (97, keys["back_down"])]
    assert [
        fault["at_ms"] + 135,
        "before:fault:link_loss",
        "disconnect",
        "-",
        "",
        "link_loss",
    ] in trace.device
    assert rows["reconnect:fault:link_loss"]["call"]["first_handle"] == 257
    assert frames("probe:reconnected") == [(i * 97, keys["legs_up"]) for i in range(3)] + release(
        201
    )
    rejects = {"preset_flat", "memory_program_1"}
    if model == "HE150":
        rejects.update(f"memory_program_{slot}" for slot in range(2, 5))
        for name in ("button:save_position", *(f"memory_recall_{i}" for i in range(1, 5))):
            assert frames(name) == [(0, keys[name]), (97, keys[name])] + release(104)
        assert frames("probe:reconnected_slot") == [
            *frames("memory_recall_1"),
            (1081, keys["back_up"]),
            (1171, keys["back_up"]),
            *release(1178),
        ]
        _assert_indicators(trace, keys, rev)
    else:
        rejects.add("memory_recall_1")
        assert "button:save_position" not in rows
        assert not trace.published and not any(r[2] == "notify" for r in trace.device)
    assert {
        name for name, row in rows.items() if row.get("intended") and not frames(name)
    } == rejects


def _assert_indicators(trace: wire_contract.Timeline, keys: dict[str, str], rev: int) -> None:
    events = [(i, row) for i, row in enumerate(trace.device, 1) if row[2] == "notify"]
    assert len(events) == 10
    for n, (index, event) in enumerate(events):
        link, offset = divmod(n, 8)
        slot, released = divmod(offset, 2)
        key = f"memory_recall_{slot + 1}"
        name = "probe:reconnected_slot" if link else key
        op = trace.operations[event[1] - 1]
        assert op.command == name and op.payload.hex() == keys["stop" if released else key]
        header = ("e5fe", "04")[rev] + ("06", "07")[released]
        expected = header + ("00100000", "00200000", "00400000", "00800000")[slot]
        assert event == [op.at_ms + 7, event[1], "notify", RX, expected, link]
        assert [r for r in trace.published if r[1] == index] == [
            [
                event[0],
                index,
                "state",
                f"hastens_preset_{i + 1}_selected",
                i == slot and not released,
            ]
            for i in range(4)
        ]
    lost, event = next((i, r) for i, r in enumerate(trace.device, 1) if r[2] == "disconnect")
    assert [r[3:] for r in trace.published if r[:2] == [event[0], lost]] == [
        [f"hastens_preset_{slot}_selected", None] for slot in range(1, 5)
    ]


def test_replay_distinguishes_stale_slot_feedback() -> None:
    data = wire_store.load(family="hastens")
    sid = "hastens:he150:p2"
    reports = [r for r in data["scenarios"][sid]["info"]["device"] if r[2] == "notify"]
    with asyncio.Runner(debug=False) as runner:
        assert not runner.run(wire_snapshot.replay(data, [sid]))
        reports[2][4] = reports[0][4]
        assert "published" in runner.run(wire_snapshot.replay(data, [sid]))[sid]
