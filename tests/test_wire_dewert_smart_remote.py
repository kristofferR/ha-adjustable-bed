"""DEWERT smart remote 2.1 (14) A110 session and aggregate key captures."""

from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import Mock

import pytest

from scripts import wire_snapshot
from scripts.wire_beds import Route
from scripts.wire_beds.dewert_smart_remote import build
from scripts.wire_contract import ordered, read_json, timeline
from scripts.wire_inputs import case

_FIXTURES = Path(__file__).parent / "fixtures"
_SNAPSHOT = _FIXTURES / "wire_snapshot/dewert_smart_remote.json"
_VECTORS = read_json(_FIXTURES / "dewert_smart_remote_vectors.json")
_CONTROL = "62741523-52f9-8864-b1ab-3b3a8d65950b"
_TX = "62741525-52f9-8864-b1ab-3b3a8d65950b"
_RX = "62741625-52f9-8864-b1ab-3b3a8d65950b"
_MARKER = "00001721-0000-1000-8000-00805f9b34fb"
_QUERY = "90311625-25fa-3346-12ef-3cfb7a2556ac"
_RANGE = "90311725-25fa-3346-12ef-3cfb7a2556ac"
_INFO = {
    f"0000{row['characteristic']}-0000-1000-8000-00805f9b34fb": bytes.fromhex(row["input_bytes"])
    for row in _VECTORS["dis_responses"]
}
_BASE = "dewert_smart_remote"
_RANGE_CASE = "dewert_smart_remote:p1b"
_HEAD_LIFT = "dewert_smart_remote:head_lift"
_POLL = bytes.fromhex(_VECTORS["poll"]["P1B"])


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("sid", [_BASE, _RANGE_CASE, _HEAD_LIFT])
def test_controls_partial_release_and_stop(sid: str, instant: int) -> None:
    snapshot = read_json(_SNAPSHOT)
    captured = snapshot["scenarios"][sid]
    info = captured["info"]
    assert info["receiver"] == "model" and info["time_controls"] == []
    overlay = info["second"] if instant else {}
    rows = dict(ordered(captured["commands"], overlay.get("commands", {})))
    run = timeline(captured, snapshot["chars"], instant)
    assert not overlay.get("interrupted_writes", info.get("interrupted_writes"))
    p1b = sid != _BASE
    fmt = "P1B" if p1b else "P1A"
    keys = {row[0]: bytes.fromhex(row[5 if p1b else 4]) for row in _VECTORS["control_rows"]}
    zero = bytes.fromhex(_VECTORS["release"][fmt])
    both = bytes.fromhex(_VECTORS["compose"][fmt])
    assert all(
        op.kind is p1b and op.characteristic == (_QUERY if op.payload == b"\x01\x02" else _TX)
        for op in run.operations
        if not isinstance(op.kind, str)
    )

    def writes(name: str) -> list[tuple[int, bytes]]:
        return [
            (op.at_ms - rows[name]["at_ms"], op.payload)
            for op in run.operations
            if op.command == name
        ]

    def release(end: int) -> list[tuple[int, bytes]]:
        return [(end + i * 90, zero) for i in range(11)]

    def held(key: bytes, end: int) -> list[tuple[int, bytes]]:
        return [(0, key), *((t, key) for t in range(7, end, 90)), *release(end)]

    motors = {"head": "back", "lift": "bed_height"}
    probes = {"preset_flat", "memory_recall_1", "memory_program_1"}
    if sid != _HEAD_LIFT:
        motors.update(foot="legs", reset="combined", chair="chair")
        assert writes("button:toggle_lamp") == held(keys["lamp"], 270)
        assert writes("hold_lamp") == held(keys["lamp"], 1004)
    else:
        probes.update(("legs_up", "legs_down", "feet_up", "feet_down"))
        assert (
            not {
                "button:toggle_lamp",
                "hold_lamp",
                "cover:legs_open",
                "cover:combined_open",
                "cover:chair_open",
            }
            & rows.keys()
        )
        # STOP at 3 ms precedes the very first refresh. The initial write settles at 7 ms.
        assert rows["stop:early_lift"]["call"]["stop_after_ms"] == 3
        assert writes("stop:early_lift") == [
            (0, keys["lift-up"]),
            *((7 + i * 90, zero) for i in range(12)),
        ]
    assert writes("button:toggle_under_bed_light") == held(keys["ubb"], 270)
    assert writes("hold_under_bed_light") == held(keys["ubb"], 1004)
    for name, motor in motors.items():
        for direction, action in (("up", "open"), ("down", "close")):
            key = keys[f"{name}-{direction}"]
            assert writes(f"cover:{motor}_{action}") == held(key, 270)
            assert writes(f"hold_{motor}_{direction}") == held(key, 1004)
    assert writes("stop_all") == [(0, zero)]
    assert rows["release_stream"]["status"] == "no_writes"
    assert writes("overlap:head_and_lift") == [
        *((t, keys["head-up"]) for t in (0, 7, 90)),
        (120, both),
        (210, both),
        *((t, keys["lift-up"]) for t in (300, 390, 480)),
        *release(520),
    ]
    for name, end in (("lease:expire", 2000), ("lease:stop", 1375)):
        row = rows[name]
        assert (row["call"]["mode"], row["call"]["duration_ms"], row["call"]["renew_after_ms"]) == (
            "stream",
            1200,
            800,
        )
        assert row["status"] == "ok" and row["ended_ms"] == end
        assert row["before_release"] == 1 + len(range(7, end, 90))
        assert writes(name) == held(keys["head-up"], end)

    assert {n for n, row in rows.items() if row["status"] == "error"} == (
        probes | {"fault:link_loss"} if sid == _RANGE_CASE else probes
    )
    for name in probes:
        assert rows[name]["error"] == "ServiceValidationError" and rows[name]["intended"]
        assert not writes(name)
    if sid == _RANGE_CASE:
        fault = rows["fault:link_loss"]
        assert fault["intended"] and fault["error"] == "BedNotConnectedError"
        assert fault["elapsed_ms"] == 187
        assert writes("fault:link_loss") == [(t, keys["head-up"]) for t in (0, 7, 97)]
        assert [e for e in run.device if e[2] == "disconnect"] == [
            [fault["at_ms"] + 150, "before:fault:link_loss", "disconnect", "-", "", "link_loss"]
        ]
        assert rows["reconnect:fault:link_loss"]["call"]["first_handle"] == 257
        assert writes("after_reconnect:light") == held(keys["ubb"], 270)


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("sid", [_BASE, _RANGE_CASE, _HEAD_LIFT])
def test_subscriptions_polls_and_indicator_publications(sid: str, instant: int) -> None:
    snapshot = read_json(_SNAPSHOT)
    captured = snapshot["scenarios"][sid]
    overlay = captured["info"]["second"] if instant else {}
    rows = dict(ordered(captured["commands"], overlay.get("commands", {})))
    run = timeline(captured, snapshot["chars"], instant)
    p1b = sid != _BASE
    fmt = "P1B" if p1b else "P1A"
    replies = {row["id"]: bytes.fromhex(row["input_bytes"]) for row in _VECTORS["feedback"]}
    startup = [("notify", _RX, b"")]
    if sid == _RANGE_CASE:
        startup[:0] = [("notify", _RANGE, b""), (True, _QUERY, b"\x01\x02")]
    if sid == _HEAD_LIFT:
        startup.extend(("read", uuid, b"") for uuid in _INFO)
    if p1b:
        startup.append((True, _TX, _POLL))
    if sid == _HEAD_LIFT:
        startup.append((True, _TX, _POLL))
        assert [(e[3], bytes.fromhex(e[4])) for e in run.device if e[2] == "value"] == list(
            _INFO.items()
        )
        assert [
            op.at_ms for op in run.operations if op.command == "connect" and op.payload == _POLL
        ] == [0, 2007]
    for name in ("connect", "reconnect:fault:link_loss") if sid == _RANGE_CASE else ("connect",):
        assert [
            (op.kind, op.characteristic, op.payload) for op in run.operations if op.command == name
        ] == startup
    background = [op.payload for op in run.operations if op.command == "background"]
    assert background == ([_POLL] * 3 if p1b else [])
    assert [v for *_, k, v in run.published if k == "format"] == [fmt]
    assert [v for *_, k, v in run.published if k == "device_information"] == [
        {
            "manufacturer": "A01",
            "model": "A02",
            "hardware": "A04",
            "firmware": "A05",
            "software": "A06",
        }
        if sid == _HEAD_LIFT
        else {}
    ]

    # Compare the actual notification source and the diagnostic values sampled on that event.
    edges = {
        "hold_lamp": ("set", 433),
        "button:toggle_lamp": ("set", 433),
        "hold_under_bed_light": ("clear-07", 304),
        "button:toggle_under_bed_light": ("clear-07", 304),
        "after_reconnect:light": ("clear-07", 304),
        "overlap:head_and_lift": ("xor", 433),
    }
    assert [e[1] for e in run.device if e[2] == "notify"] == [
        i
        for i, op in enumerate(run.operations, 1)
        if op.payload in (_POLL, b"\x01\x02")
        or (not p1b and op.kind == "notify")
        or (
            op.command in edges
            and op.at_ms
            == rows[op.command]["at_ms"] + (120 if op.command == "overlap:head_and_lift" else 0)
        )
    ]
    for ordinal, (at, source, kind, uuid, value, *_) in enumerate(run.device, 1):
        if kind != "notify":
            continue
        op = run.operations[source - 1]
        assert at == op.at_ms + (0 if op.kind == "notify" else 7)
        state = {
            k: v
            for t, index, tag, k, v in run.published
            if t == at and index == ordinal and tag == "diagnostic"
        }
        if uuid == _RANGE:
            assert (op.characteristic, op.payload) == (_QUERY, b"\x01\x02")
            assert bytes.fromhex(value) == bytes.fromhex(_VECTORS["cs_response"]["input_bytes"])
            assert state == {"indicator_mask": 0, "app_status": 0, "range_display": -8}
            continue
        assert uuid == _RX
        if op.command in edges:
            reply, mask = edges[op.command]
            if reply == "xor":
                assert op.payload == bytes.fromhex(_VECTORS["compose"][fmt])
            else:
                assert op.payload == bytes.fromhex(
                    _VECTORS["control_rows"][10 if reply == "set" else 11][5 if p1b else 4]
                )
        else:
            assert (op.characteristic, op.payload) == ((_TX, _POLL) if p1b else (_RX, b""))
            reply, mask = "snapshot-odd", 304
        assert bytes.fromhex(value) == replies[f"{fmt}-{reply}"]
        assert state == {
            "indicator_mask": mask,
            "app_status": 65,
            "range_display": -8 if sid == _RANGE_CASE else None,
        }


async def test_empty_writer_override_refuses_setup_before_subscribing() -> None:
    scenario, layout = case(_BASE)
    layout["properties"]["*"] = ["write"]
    layout["properties"][_TX] = []
    route = Route(
        scenario.bed_type, scenario.protocol_variant, "example", layout, scenario.entry_data
    )
    assert build(route) is None
    clock = wire_snapshot.FakeClock()
    recorder = wire_snapshot.Recorder(clock)
    with wire_snapshot.deterministic_process_state(), wire_snapshot.virtual_time(clock):
        configured, client = wire_snapshot.capture_client(scenario, recorder, layout, family=_BASE)
        controller = await wire_snapshot._build(configured, client)
        assert await wire_snapshot._connect(controller, recorder, clock) == {
            "status": "error",
            "error": "BedNotConnectedError",
            "detail": "This receiver does not offer the expected DEWERT write and notification channels.",
            "writes": [],
        }
    assert recorder.operations == 0 and not recorder.device and not recorder.published


def test_receiver_requires_service_scoped_marker_and_complete_release() -> None:
    scenario, layout = case(_BASE)
    layout["services"]["another"] = [_MARKER]
    route = Route(
        scenario.bed_type, scenario.protocol_variant, "example", layout, scenario.entry_data
    )
    recipe = build(route)
    assert recipe
    bed, notify = recipe.bed, Mock()
    up = bytes.fromhex(_VECTORS["control_rows"][0][4])
    zero = bytes.fromhex(_VECTORS["release"]["P1A"])
    with pytest.raises(ValueError, match="setup"):
        bed.respond("write", _TX, up, 7, notify)
    bed.respond("subscribe", _RX, b"", 7, notify)
    with pytest.raises(ValueError, match="poll"):
        bed.respond("write", _TX, _POLL, 14, notify)
    for bad in (bytes.fromhex(_VECTORS["control_rows"][0][5]), up[:-1] + b"\xff"):
        with pytest.raises(ValueError, match="key"):
            bed.respond("write", _TX, bad, 14, notify)
    bed.respond("write", _TX, up, 14, notify)
    with pytest.raises(ValueError, match="before release"):
        bed.respond("write", _TX, bytes.fromhex(_VECTORS["control_rows"][1][4]), 21, notify)
    # A second key pressed before the first tick still needs the long release.
    bed.respond("write", _TX, bytes.fromhex(_VECTORS["compose"]["P1A"]), 21, notify)
    for i in range(11):
        bed.respond("write", _TX, zero, 28 + i * 90, notify)
    with pytest.raises(ValueError, match="incomplete"):
        bed.respond("before", "-", b"", 1000, notify)
    bed.respond("write", _TX, zero, 1018, notify)
    bed.respond("before", "-", b"", 1019, notify)
    assert (
        bed.intended(
            "legs_up",
            "ServiceValidationError",
            "Contract Test Bed does not support Movement.",
            declared=False,
        )
        is None
    )
    layout["services"][_CONTROL].extend([_MARKER, _MARKER])
    assert build(route) is None


def test_p1b_feedback_postpones_polls_and_release_blocks_them() -> None:
    scenario, layout = case(_RANGE_CASE)
    route = Route(
        scenario.bed_type, scenario.protocol_variant, "example", layout, scenario.entry_data
    )
    recipe = build(route)
    assert recipe
    bed, notify = recipe.bed, Mock()
    bed.respond("subscribe", _RANGE, b"", 0, notify)
    bed.respond("write", _QUERY, b"\x01\x02", 7, notify)
    bed.respond("subscribe", _RX, b"", 7, notify)
    bed.respond("write", _TX, _POLL, 14, notify)
    with pytest.raises(ValueError, match="poll"):
        bed.respond("write", _TX, _POLL, 2013, notify)
    bed.respond("write", _TX, _POLL, 2014, notify)
    bed.respond("write", _TX, bytes.fromhex(_VECTORS["control_rows"][0][5]), 2021, notify)
    bed.respond("write", _TX, bytes.fromhex(_VECTORS["release"]["P1B"]), 2028, notify)
    with pytest.raises(ValueError, match="poll"):
        bed.respond("write", _TX, _POLL, 4014, notify)


def test_replay_detects_stale_set_in_place_of_clear() -> None:
    snapshot = read_json(_SNAPSHOT)
    reports = [e for e in snapshot["scenarios"][_RANGE_CASE]["info"]["device"] if e[3] == _RX]
    assert [r[4] for r in reports[1:3]] == ["02060081", "02070081"]
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire_snapshot.replay(snapshot, [_RANGE_CASE])) == {}
        reports[2][4] = reports[1][4]
        assert runner.run(wire_snapshot.replay(snapshot, [_RANGE_CASE]))[_RANGE_CASE].startswith(
            "published at"
        )
