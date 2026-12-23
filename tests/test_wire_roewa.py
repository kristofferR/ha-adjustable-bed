"""RÖWA Fernbedienung 1.1.0 action literals and masked feedback on both links."""

import asyncio
import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.roewa import build

TX = "62741525-52f9-8864-b1ab-3b3a8d65950b"
RX = "62741625-52f9-8864-b1ab-3b3a8d65950b"
NAME = "90311625-25fa-3346-12ef-3cfb7a2556ac"
FW = "00002a26-0000-1000-8000-00805f9b34fb"
MODEL = "00002a24-0000-1000-8000-00805f9b34fb"
FIXTURES = Path(__file__).parent / "fixtures/roewa"
VECTORS = {
    v["id"]: bytes.fromhex(v["expected_bytes"])
    for v in json.loads((FIXTURES / "vectors.json").read_text())["vectors"]
}
DIRECTIONS = {
    "head": ("V02", "V03"),
    "back": ("V04", "V05"),
    "legs": ("V06", "V07"),
    "feet": ("V08", "V09"),
}


def test_role_properties_activation_and_local_latch() -> None:
    case, layout = wire_inputs.case("roewa")
    route = Route(
        case.bed_type,
        case.protocol_variant,
        case.id,
        layout,
        case.entry_data,
        case.receiver_options,
    )
    props = layout["properties"]
    props["*"] = ["write"]
    props[TX] = []
    assert build(route) is None
    del props[TX]
    props[RX] = ["read"]
    assert build(route) is None
    props[RX] = ["read", "indicate"]
    recipe = build(route)
    assert recipe
    bed, notify = recipe.bed, Mock()
    with pytest.raises(ValueError, match="setup"):
        bed.respond("write", TX, VECTORS["V15"], 0, notify)
    assert bed.respond("read", FW, b"", 0, notify) == b"1.0"
    assert bed.respond("read", MODEL, b"", 0, notify) == b"Roewa"
    bed.respond("subscribe", RX, b"", 0, notify)
    notify.assert_not_called()
    bed.respond("write", TX, VECTORS["V15"], 7, notify)
    for invalid in ("040200000001", "040200000040", "040200000000"):
        with pytest.raises(ValueError, match="key"):
            bed.respond("write", TX, bytes.fromhex(invalid), 10, notify)
    with pytest.raises(ValueError, match="name"):
        bed.respond("write", NAME, bytes.fromhex("0404f09f9880"), 15, notify)
    bed.respond("write", NAME, bytes.fromhex("0204f09f9880"), 20, notify)
    bed.respond("write", TX, VECTORS["V10"], 27, notify)
    with pytest.raises(ValueError, match="overlapping"):
        bed.respond("write", TX, VECTORS["V11"], 276, notify)
    bed.respond("write", TX, VECTORS["V11"], 277, notify)
    notify.assert_called_with(RX, bytes.fromhex("000b0002000000030000"))
    assert (
        bed.intended(
            "back_up",
            "ServiceValidationError",
            "Contract Test Bed does not support back.",
            declared=False,
        )
        is None
    )
    assert bed.intended("head_up", "ServiceValidationError", "different", declared=False) is None


@pytest.mark.parametrize("instant", (0, 1))
@pytest.mark.parametrize(
    ("sid", "missing"),
    [
        ("roewa", {"head", "feet"}),
        ("roewa:remote2Drive", {"head", "feet"}),
        ("roewa:remote3Drive", {"head"}),
        ("roewa:remote4Drive", set()),
    ],
)
def test_layout_vectors_leases_and_reactivation(sid: str, missing: set[str], instant: int) -> None:
    data = wire_store.load(family="roewa")
    case = data["scenarios"][sid]
    info = case["info"]
    overlay = info["second"] if instant else {}
    rows = dict(wire_contract.ordered(case["commands"], overlay.get("commands", {})))
    trace = wire_contract.timeline(case, data["chars"], instant)
    assert not overlay.get("interrupted_writes", info.get("interrupted_writes"))
    assert not info["time_controls"]

    def frames(command: str) -> list[tuple[int, bytes]]:
        return [
            (op.at_ms - rows[command]["at_ms"], op.payload)
            for op in trace.operations
            if op.command == command
        ]

    for name in ("connect", "reconnect:fault:link_loss"):
        assert [op[2:] for op in trace.operations if op.command == name] == [
            (FW, "read", b""),
            (MODEL, "read", b""),
            (RX, "notify", b""),
            (TX, True, VECTORS["V15"]),
        ]
    assert [r[3:] for r in trace.device if r[2] == "value"] == [
        [FW, "312e30"],
        [MODEL, "526f657761"],
    ] * 2
    assert all(
        op.kind is True and op.characteristic == (NAME if "rename" in op.command else TX)
        for op in trace.operations
        if op.command not in {"connect", "reconnect:fault:link_loss"}
    )
    assert frames("probe:rename_ab") == [(0, VECTORS["V16"])]
    assert frames("rename_device") == [(0, b"\x03\x04Bed")]
    for axis, ids in DIRECTIONS.items():
        for direction, vector in zip(("up", "down"), ids, strict=True):
            name = f"{axis}_{direction}"
            if axis in missing:
                assert (
                    rows[name]["intended"] and rows[name]["status"] == "error" and not frames(name)
                )
            else:
                assert frames(name) == [(i * 87, VECTORS[vector]) for i in range(10)]
    assert frames("preset_flat") == [(i * 87, VECTORS["V00"]) for i in range(10)]
    for slot in range(1, 5):
        recall = [(i * 87, VECTORS[f"V{10 + slot}"]) for i in range(10)]
        assert frames(f"memory_recall_{slot}") == recall
        assert frames(f"memory_program_{slot}") == [
            (0, VECTORS["V10"]),
            *((257 + t, frame) for t, frame in recall),
        ]
    for name in ("lights_toggle", "lights_on", "lights_off"):
        assert frames(name) == [(0, VECTORS["V01"])]
    assert rows["probe:lights_off_again"]["status"] == "no_writes"
    for end, limit in (("expire", 2000), ("stop", 1375)):
        name = f"lease:{end}"
        assert rows[name]["call"]["renew_after_ms"] == 800
        assert rows[name]["ended_ms"] == limit
        assert frames(name) == [(t, VECTORS["V04"]) for t in range(0, limit, 87)]
        assert rows[name]["before_release"] == len(frames(name))
    fault = rows["fault:link_loss"]
    assert fault["intended"] and fault["error"] == "BedNotConnectedError"
    assert fault["elapsed_ms"] == 174
    assert frames("fault:link_loss") == [(0, VECTORS["V05"]), (87, VECTORS["V05"])]
    assert [
        fault["at_ms"] + 135,
        "before:fault:link_loss",
        "disconnect",
        "-",
        "",
        "link_loss",
    ] in trace.device
    assert rows["reconnect:fault:link_loss"]["call"]["first_handle"] == 257
    assert frames("probe:reconnected") == [(i * 87, VECTORS["V06"]) for i in range(10)]

    _assert_indicators(trace)


def _assert_indicators(trace: wire_contract.Timeline) -> None:
    off, light = "000b0000000000030000", "000b0002000000030000"
    store, both = "000b0001000000030000", "000b0003000000030000"
    expected = [
        ("connect", "V15", light),
        ("memory_program_1", "V10", both),
        ("memory_program_1", "V11", light),
        ("lights_toggle", "V01", off),
        ("lights_on", "V01", light),
        ("lights_off", "V01", off),
    ]
    for slot in range(2, 5):
        expected += [
            (f"memory_program_{slot}", "V10", store),
            (f"memory_program_{slot}", f"V{10 + slot}", off),
        ]
    expected += [
        ("button:roewa_memory_store", "V10", store),
        ("reconnect:fault:link_loss", "V15", store),
    ]
    events = [(i, row) for i, row in enumerate(trace.device, 1) if row[2] == "notify"]
    lost, event = next((i, r) for i, r in enumerate(trace.device, 1) if r[2] == "disconnect")
    assert [r[3:] for r in trace.published if r[:2] == [event[0], lost]] == [
        ["under_bed_lights_on", None],
        ["roewa_memory_store", None],
    ]
    for (index, event), (command, vector, report) in zip(events, expected, strict=True):
        op = trace.operations[event[1] - 1]
        assert (op.command, op.payload) == (command, VECTORS[vector])
        at = op.at_ms + 7
        assert event == [at, event[1], "notify", RX, report, int(command.startswith("reconnect:"))]
        assert [
            at,
            index,
            "state",
            "under_bed_lights_on",
            report in (light, both),
        ] in trace.published
        assert [
            at,
            index,
            "state",
            "roewa_memory_store",
            report in (store, both),
        ] in trace.published


def test_replay_detects_stale_store_indicator() -> None:
    data = wire_store.load(family="roewa")
    reports = [row for row in data["scenarios"]["roewa"]["info"]["device"] if row[2] == "notify"]
    with asyncio.Runner(debug=False) as runner:
        assert not runner.run(wire_snapshot.replay(data, ["roewa"]))
        reports[2][4] = reports[1][4]
        assert "published" in runner.run(wire_snapshot.replay(data, ["roewa"]))["roewa"]
