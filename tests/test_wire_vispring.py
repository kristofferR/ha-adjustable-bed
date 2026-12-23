"""Vispring Remote 2.1 (19) A106 key, LED and Range vectors."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from scripts import wire_snapshot
from scripts.wire_beds import Route
from scripts.wire_beds.vispring import build
from scripts.wire_contract import ordered, read_json, timeline
from scripts.wire_inputs import case

_FIXTURES = Path(__file__).parent / "fixtures"
_SNAPSHOT = _FIXTURES / "wire_snapshot/vispring.json"
_VECTORS = {
    row["id"]: bytes.fromhex(row["expected_bytes"])
    for row in json.loads((_FIXTURES / "vispring_vectors.json").read_text())
}
_CONTROL = "62741523-52f9-8864-b1ab-3b3a8d65950b"
_TX = "62741525-52f9-8864-b1ab-3b3a8d65950b"
_LED = "62741625-52f9-8864-b1ab-3b3a8d65950b"
_QUERY = "90311625-25fa-3346-12ef-3cfb7a2556ac"
_RANGE = "90311725-25fa-3346-12ef-3cfb7a2556ac"
_MAKER = "00002a29-0000-1000-8000-00805f9b34fb"
_MODEL = "00002a24-0000-1000-8000-00805f9b34fb"


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize(("sid", "plain"), [("vispring", False), ("vispring:plain", True)])
def test_vispring_session_controls_and_leases(sid: str, plain: bool, instant: int) -> None:
    snapshot = read_json(_SNAPSHOT)
    captured = snapshot["scenarios"][sid]
    info = captured["info"]
    assert info["receiver"] == "model" and info["time_controls"] == []
    keys = [_VECTORS[f"K{int(plain)}-{i:02}"] for i in range(1, 11)]
    up, zero = keys[0], keys[-1]
    # The two layouts exercise opposite ATT modes. Only the plain fixture offers CSS.
    startup = [("notify", _LED, b""), *(("read", uuid, b"") for uuid in (_MAKER, _MAKER, _MODEL))]
    if plain:
        startup[:0] = [("notify", _RANGE, b""), (True, _QUERY, _VECTORS["CSS-REQ"])]
    controls = (
        "back_up",
        "back_down",
        "legs_up",
        "legs_down",
        "cover:combined_open",
        "cover:combined_close",
        "button:socket",
        "button:lock",
        "button:light",
    )
    overlay = info["second"] if instant else {}
    rows = dict(ordered(captured["commands"], overlay.get("commands", {})))
    run = timeline(captured, snapshot["chars"], instant)
    assert not overlay.get("interrupted_writes", info.get("interrupted_writes"))
    assert all(
        op.kind is plain
        and op.characteristic == (_QUERY if op.payload == _VECTORS["CSS-REQ"] else _TX)
        for op in run.operations
        if not isinstance(op.kind, str)
    )
    assert [op.characteristic for op in run.operations if op.kind == "unnotify"] == (
        [_LED, _RANGE] if plain else [_LED]
    )
    for name in ("connect", "reconnect:fault:link_loss") if plain else ("connect",):
        assert [
            (op.kind, op.characteristic, op.payload) for op in run.operations if op.command == name
        ] == startup
        assert [
            (e[3], bytes.fromhex(e[4]))
            for e in run.device
            if e[2] == "value" and run.operations[e[1] - 1].command == name
        ] == [
            (_MAKER, b"Fixture"),
            (_MAKER, b"Fixture"),
            (_MODEL, b"Model A"),
        ]

    def writes(name: str) -> list[tuple[int, bytes]]:
        return [
            (op.at_ms - rows[name]["at_ms"], op.payload)
            for op in run.operations
            if op.command == name
        ]

    def press(frame: bytes, end: int) -> list[tuple[int, bytes]]:
        return [
            *((t, frame) for t in range(0, end, 90)),
            (end, zero),
            *((end + 7 + t * 90, zero) for t in range(10)),
        ]

    for name, key in zip(controls, keys[:-1], strict=True):
        assert writes(name) == press(key, 90 if name.startswith("button:") else 180)
    assert writes("stop_all") == [(0, zero)]
    for name, end in (("lease:expire", 2000), ("lease:stop", 1375)):
        row = rows[name]
        assert row["status"] == "ok" and row["ended_ms"] == end
        assert (
            row["call"]["mode"],
            row["call"]["duration_ms"],
            row["call"]["renew_after_ms"],
        ) == ("stream", 1200, 800)
        assert row["before_release"] == len(range(0, end, 90))
        assert writes(name) == press(up, end)

    rejected = {"preset_flat", "memory_recall_1", "memory_program_1"}
    assert {n for n, row in rows.items() if row["status"] == "error"} == (
        rejected | {"fault:link_loss"} if plain else rejected
    )
    for name in rejected:
        assert rows[name]["error"] == "ServiceValidationError" and rows[name]["intended"]
        assert not writes(name)
    if plain:
        assert writes("fault:link_loss") == [(0, up), (90, up)]
        fault = rows["fault:link_loss"]
        assert fault["intended"] and fault["error"] == "BedNotConnectedError"
        assert fault["elapsed_ms"] == 180
        assert [e for e in run.device if e[2] == "disconnect"] == [
            [fault["at_ms"] + 150, "before:fault:link_loss", "disconnect", "-", "", "link_loss"]
        ]
        assert rows["reconnect:fault:link_loss"]["call"]["first_handle"] == 257
        assert writes("after_reconnect:light") == press(keys[8], 90)

    # The status octet survives incremental LED updates only on its original link.
    assert [e[1] for e in run.device if e[3] == _RANGE] == [
        i for i, op in enumerate(run.operations, 1) if op.characteristic == _QUERY
    ]
    replies = []
    for ordinal, (at, source, kind, uuid, value, *_) in enumerate(run.device, 1):
        if kind != "notify":
            continue
        op = run.operations[source - 1]
        assert at == op.at_ms + 7 and op.kind is plain
        if uuid == _RANGE:
            assert (op.characteristic, op.payload, bytes.fromhex(value)) == (
                _QUERY,
                _VECTORS["CSS-REQ"],
                _VECTORS["CSS-RX"],
            )
            continue
        assert (op.characteristic, uuid) == (_TX, _LED)
        assert op.at_ms == rows[op.command]["at_ms"]
        state = {
            k: v
            for _, index, tag, k, v in run.published
            if index == ordinal and tag == "diagnostic"
        }
        replies.append((op.command, value, state["led_mask"], state["status_octet"]))
    status = 0x83 if plain else None
    expected = [
        ("button:socket", _VECTORS["LED-07" if plain else "LED-08"].hex(), 0x04000200, status),
        (
            "button:lock",
            _VECTORS["LED-02"].hex() if plain else "e5fe0700000200",
            0x04000000,
            status,
        ),
        ("button:light", "040800020000" if plain else _VECTORS["LED-03"].hex(), 0x04020000, status),
    ]
    if plain:
        expected.append(("after_reconnect:light", "040800020000", 0x20000, None))
    assert replies == expected
    assert [v for _, _, _, k, v in run.published if k == "css_range"] == (
        [-40, -40] if plain else [None]
    )
    assert [v for _, _, _, k, v in run.published if k == "frame_format"] == [
        "plain" if plain else "gateway"
    ]


def test_unreadable_information_refuses_setup_without_traffic() -> None:
    snapshot = read_json(_SNAPSHOT)
    sid = "vispring:unreadable_info"
    scenario, layout = case(sid)
    recipe = build(Route(scenario.bed_type, None, "example", layout, {}))
    assert recipe
    with pytest.raises(ValueError, match="unreadable"):
        recipe.bed.respond("subscribe", _LED, b"", 0, Mock())
    captured = snapshot["scenarios"][sid]
    for instant in (0, 1):
        rows = ordered(
            captured["commands"], captured["info"]["second"]["commands"] if instant else {}
        )
        assert rows[0][0] == "connect" and rows[0][1]["error"] == "BedNotConnectedError"
        assert rows[0][1]["detail"] == (
            "Home Assistant could not verify the selected Vispring receiver's Bluetooth "
            "control, notification and device information channels."
        )
        assert all(row["status"] == "error" and row["intended"] for _, row in rows)
        assert dict(rows)["button:socket"]["error"] == "BedNotConnectedError"
        assert dict(rows)["stop_all"]["error"] == "BedNotConnectedError"
        assert timeline(captured, snapshot["chars"], instant) == ([], [], [])


@pytest.mark.parametrize("plain", [False, True])
def test_receiver_guards_setup_key_changes_and_partial_release(plain: bool) -> None:
    scenario, layout = case("vispring:plain" if plain else "vispring")
    route = Route(scenario.bed_type, None, "example", layout, {})
    recipe = build(route)
    assert recipe
    bed, notify = recipe.bed, Mock()
    up, legs, mixed, zero = (_VECTORS[f"K{int(plain)}-{i:02}"] for i in (1, 3, 11, 10))
    with pytest.raises(ValueError, match="setup"):
        bed.respond("write", _TX, up, 0, notify)
    if plain:
        bed.respond("subscribe", _RANGE, b"", 0, notify)
        with pytest.raises(ValueError, match="Range"):
            bed.respond("write", _QUERY, b"\x01\x03", 7, notify)
        bed.respond("write", _QUERY, _VECTORS["CSS-REQ"], 7, notify)
        notify.assert_called_once_with(_RANGE, _VECTORS["CSS-RX"])
    bed.respond("subscribe", _LED, b"", 7, notify)
    bed.respond("read", _MAKER, b"", 7, notify)
    with pytest.raises(ValueError, match="setup"):
        bed.respond("read", _MODEL, b"", 7, notify)
    bed.respond("read", _MAKER, b"", 7, notify)
    bed.respond("read", _MODEL, b"", 7, notify)
    for bad in (b"\x00\x04", _VECTORS[f"K{int(not plain)}-01"], up[:-1] + b"\xff"):
        with pytest.raises(ValueError, match="key"):
            bed.respond("write", _TX, bad, 14, notify)
    bed.respond("write", _TX, up, 14, notify)
    with pytest.raises(ValueError, match="before release"):
        bed.respond("write", _TX, legs, 104, notify)
    bed.respond("write", _TX, mixed, 104, notify)
    bed.respond("write", _TX, legs, 194, notify)
    with pytest.raises(ValueError, match="missing Vispring release"):
        bed.respond("before", "-", b"", 205, notify)
    for i in range(11):
        bed.respond("write", _TX, zero, 220 + i * 90, notify)
    bed.respond("before", "-", b"", 1200, notify)
    assert (
        bed.intended("preset_flat", "ServiceValidationError", "Wrong reason", declared=False)
        is None
    )
    assert (
        bed.intended(
            "preset_flat",
            "ServiceValidationError",
            "Contract Test Bed does not support Flat.",
            declared=True,
        )
        is None
    )
    descriptor = layout["descriptors"][_LED].pop()
    assert build(route) is None
    layout["descriptors"][_LED].append(descriptor)
    layout["services"][_CONTROL].remove(_LED)
    assert build(route) is None


def test_replaying_a_stale_socket_report_instead_of_clear_changes_diagnostics() -> None:
    snapshot = read_json(_SNAPSHOT)
    sid = "vispring:plain"
    leds = [e for e in snapshot["scenarios"][sid]["info"]["device"] if e[3] == _LED]
    assert [bytes.fromhex(e[4]) for e in leds[:2]] == [_VECTORS["LED-07"], _VECTORS["LED-02"]]
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire_snapshot.replay(snapshot, [sid])) == {}
        leds[1][4] = leds[0][4]
        assert runner.run(wire_snapshot.replay(snapshot, [sid]))[sid].startswith("published at")
