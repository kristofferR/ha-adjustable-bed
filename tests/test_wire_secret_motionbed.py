"""Secret Motion Bed 1.0.2 (7), A71 UART, busy replies and release behavior."""

import json
from pathlib import Path

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.secret_motionbed import _SecretMotionBed, build

_FAMILY = "secret_motionbed"
_SERVICE = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_RX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_TX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_CCCD = "00002902-0000-1000-8000-00805f9b34fb"
_VECTORS = json.loads(
    (Path(__file__).parent / "fixtures/secret_motionbed_vectors.json").read_bytes()
)
_SEND = {key: bytes.fromhex(value) for key, value in _VECTORS["tx"].items()}
_REPLY = {row["id"]: bytes.fromhex(row["bytes"]) for row in _VECTORS["rx"]}


def test_uart_admission_requires_correct_properties_descriptor_and_service() -> None:
    scenario, layout = wire_inputs.case(_FAMILY)
    route = Route(_FAMILY, None, "renamed", layout, scenario.entry_data)
    layout["services"][_SERVICE].reverse()
    layout["properties"] = {"*": ["notify", "write-without-response"]}
    recipe = build(route)
    assert recipe and isinstance(recipe.bed, _SecretMotionBed)
    assert recipe.timed_lease
    for key, value in ((_RX, ["write"]), (_TX, [])):
        layout["properties"][key] = value
        assert not build(route)
        del layout["properties"][key]
    for descriptors in ([], [_CCCD, _CCCD]):
        layout["descriptors"][_TX] = descriptors
        assert not build(route)
    layout["descriptors"][_TX] = [_CCCD]
    layout["services"]["other"] = [_RX, _TX]
    assert not build(route)
    layout["service_scoped"] = True
    assert build(route)
    with pytest.raises(ValueError, match="selected UART service"):
        recipe.bed.respond_gatt("subscribe", "other", _TX, b"", 0, lambda *_: None)
    layout["services"][_SERVICE].remove(_RX)
    assert not build(route)


def test_session_gates_controls_and_cannot_hide_a_missing_release() -> None:
    bed = _SecretMotionBed(retry=False, busy_flat=False)
    events: list[bytes] = []

    def report(uuid: str, payload: bytes) -> None:
        assert uuid == _TX
        events.append(payload)

    def write(key: str, at: int) -> None:
        bed.respond_gatt("write", _SERVICE, _RX, _SEND[key], at, report)

    with pytest.raises(ValueError, match="startup window"):
        write("init", 0)
    bed.respond_gatt("subscribe", _SERVICE, _TX, b"", 0, report)
    with pytest.raises(ValueError, match="before INIT"):
        write("head_up", 200)
    with pytest.raises(ValueError, match="startup window"):
        write("init", 249)
    write("init", 250)
    with pytest.raises(ValueError, match="unexpected .* GATT"):
        bed.respond("write", _TX, _SEND["flat"], 300, report)
    # A combined direction mask and the unused receiver M1 enum are unreachable.
    for frame in ("2a000001010405000000", "2a000001030101"):
        with pytest.raises(ValueError, match="unknown .* frame"):
            bed.respond("write", _RX, bytes.fromhex(frame), 300, report)
    write("foot_down", 310)
    write("foot_down", 610)
    with pytest.raises(ValueError, match="before STOP"):
        write("flat", 700)
    with pytest.raises(ValueError, match="missing STOP"):
        bed.respond("before", "-", b"", 900, report)
    write("stop", 930)
    bed.respond("before", "-", b"", 950, report)
    write("zero_g", 960)
    assert events == [_REPLY["init-exact"], _REPLY["stop-echo"]]
    bed.respond("disconnect", "-", b"", 970, report)
    with pytest.raises(ValueError, match="before INIT"):
        write("head_up", 980)


def test_retry_windows_and_exact_memory_rejections() -> None:
    bed = _SecretMotionBed(retry=True, busy_flat=True)
    replies: list[bytes] = []

    def report(uuid: str, payload: bytes) -> None:
        assert uuid == _TX
        replies.append(payload)

    def write(key: str, at: int) -> None:
        bed.respond("write", _RX, _SEND[key], at, report)

    bed.respond("subscribe", _TX, b"", 0, report)
    write("init", 250)
    with pytest.raises(ValueError, match="before INIT"):
        write("head_up", 500)
    with pytest.raises(ValueError, match="1500 ms"):
        write("init", 1749)
    write("init", 1750)
    write("flat", 1800)
    with pytest.raises(ValueError, match="700 ms"):
        write("flat", 2499)
    write("flat", 2500)
    write("stop", 2550)
    with pytest.raises(ValueError, match="missing STOP retry"):
        bed.respond("before", "-", b"", 2600, report)
    with pytest.raises(ValueError, match="500 ms"):
        write("stop", 3049)
    write("stop", 3050)
    assert replies == [
        _REPLY["init-mismatch"],
        _REPLY["init-exact"],
        _REPLY["busy-unchecked-fields"],
        bytes.fromhex("2a400001030109"),
    ]
    reason = bed.intended
    detail = "Contract Test Bed does not support receiver memory presets."
    assert reason("memory_recall_1", "ServiceValidationError", detail, declared=False)
    assert not reason("memory_recall_1", "ServiceValidationError", detail, declared=True)
    assert not reason("memory_program_1", "ServiceValidationError", detail, declared=False)
    assert not reason("memory_recall_1", "ServiceValidationError", "invalid slot", declared=False)
    assert not reason("memory_recall_1", "TimeoutError", detail, declared=False)
    assert not reason(
        "fault:link_loss",
        "BedNotConnectedError",
        "The bed is not connected. Check that it is powered on and in range, then try again.",
        declared=True,
    )


@pytest.mark.parametrize("instant", (0, 1))
@pytest.mark.parametrize("sid", (_FAMILY, f"{_FAMILY}:retry", f"{_FAMILY}:secondary"))
def test_uart_sessions_presets_renewal_and_release(sid: str, instant: int) -> None:
    snapshot = wire_store.load(family=_FAMILY)
    case = snapshot["scenarios"][sid]
    info = case["info"]
    rows = dict(
        wire_contract.ordered(case["commands"], info["second"]["commands"] if instant else {})
    )
    trace = wire_contract.timeline(case, snapshot["chars"], instant)
    retry = sid.endswith(":retry")
    secondary = sid.endswith(":secondary")
    assert bool(info["setup"]["pair_primary"]) == secondary
    assert info["setup"]["entry_data"] == {"secret_motionbed_receiver": "AA:BB:CC:DD:EE:FF"}
    assert info["setup"]["gatt"]["descriptors"] == {_TX: [_CCCD]}
    assert not info["time_controls"] and not trace.published and not info.get("interrupted_writes")
    assert {op.payload for op in trace.operations if op.kind is False} == {
        value for key, value in _SEND.items() if key != "cccd"
    }
    assert trace.operations[-1].command == "session:unsubscribe"
    assert trace.operations[-1][2:] == (_TX, "unnotify", b"")
    # Tie every notification to the actual completed write and subscription.
    replies = []
    subscription = -1
    for ordinal, op in enumerate(trace.operations[:-1], 1):
        if op.kind == "notify":
            subscription += 1
            assert op.characteristic == _TX
            continue
        assert op.kind is False and op.characteristic == _RX
        reply = None
        if op.payload == _SEND["init"]:
            first = op.at_ms == rows[op.command]["at_ms"] + 250
            reply = _REPLY["init-mismatch" if retry and first else "init-exact"]
        elif op.payload == _SEND["stop"] and not retry:
            reply = _REPLY["stop-echo"]
        elif op.payload == _SEND["flat"] and (retry or secondary):
            reply = (
                _REPLY["busy-unchecked-fields"]
                if op.at_ms == rows[op.command]["at_ms"]
                else bytes.fromhex("2a400001030109")
            )
        if reply:
            replies.append([op.at_ms + 7, ordinal, "notify", _TX, reply.hex(), subscription])
    assert [event for event in trace.device if event[2] == "notify"] == replies

    def writes(name: str) -> list[tuple[int, bytes]]:
        return [
            (op.at_ms - rows[name]["at_ms"], op.payload)
            for op in trace.operations
            if op.command == name and op.kind is False
        ]

    startup = [(250, _SEND["init"])]
    if retry:
        startup.append((1750, _SEND["init"]))
    assert writes("connect") == startup
    assert writes("preset_flat") == [(t, _SEND["flat"]) for t in ((0, 707) if retry else (0,))]
    for preset in ("zero_g", "anti_snore"):
        assert writes(f"preset_{preset}") == [(0, _SEND[preset])]
    for action in ("memory_recall_1", "memory_program_1"):
        assert not writes(action) and rows[action]["error"] == "ServiceValidationError"
        assert rows[action]["intended"]

    def release(at: int) -> list[tuple[int, bytes]]:
        return [
            (at + offset, _SEND["stop"]) for offset in ((0, 500) if retry or secondary else (0,))
        ]

    assert writes("stop_all") == release(0)
    for axis, key in (("back", "head"), ("legs", "foot")):
        for direction in ("up", "down"):
            assert writes(f"hold_{axis}_{direction}") == [
                (ms, _SEND[f"{key}_{direction}"]) for ms in range(0, 1000, 300)
            ] + release(1000)
    assert writes("preset_tv") == [(t, _SEND["head_up"]) for t in range(0, 25000, 300)] + release(
        25000
    )
    for name, deadline, count in (("lease:expire", 2000, 7), ("lease:stop", 1375, 5)):
        row = rows[name]
        assert row["call"]["move"]["action"] == "timed_move"
        assert row["call"]["duration_ms"] == 1200 and row["call"]["renew_after_ms"] == 800
        assert (row["ended_ms"], row["before_release"]) == (deadline, count)
        cleanup = release(deadline)
        if name == "lease:stop":
            # The independent explicit STOP follows the gesture's completed release.
            cleanup += release(cleanup[-1][0] + 7)
        assert writes(name) == [(t, _SEND["head_down"]) for t in range(0, deadline, 300)] + cleanup

    if retry:
        lost = rows["fault:link_loss"]
        assert writes("fault:link_loss") == [(0, _SEND["foot_up"]), (300, _SEND["foot_up"])]
        assert [
            lost["at_ms"] + 450,
            "before:fault:link_loss",
            "disconnect",
            "-",
            "",
            "link_loss",
        ] in trace.device
        assert (
            lost["intended"]
            and lost["error"] == "BedNotConnectedError"
            and lost["elapsed_ms"] == 600
        )
        reconnect = rows["reconnect:fault:link_loss"]
        assert reconnect["at_ms"] == lost["at_ms"] + 600
        assert reconnect["handles"] == [[258, _RX], [259, _TX]]
        assert writes("reconnect:fault:link_loss") == startup
        assert writes("after_reconnect:preset") == [(0, _SEND["zero_g"])]


@pytest.mark.parametrize(
    "sid,replace,expected",
    [
        (_FAMILY, "stop-echo", "plan_end_ms"),
        (f"{_FAMILY}:retry", "busy-unchecked-fields", "command preset_flat"),
    ],
)
async def test_replay_detects_stale_ready_instead_of_real_acknowledgment(
    sid: str, replace: str, expected: str
) -> None:
    snapshot = wire_store.load(family=_FAMILY)
    events = snapshot["scenarios"][sid]["info"]["device"]
    early = next(event for event in events if event[4] == _REPLY["init-exact"].hex())
    late = next(event for event in reversed(events) if event[4] == _REPLY[replace].hex())
    assert early[0] < late[0]
    late[4] = early[4]
    failures = await wire_snapshot.replay(snapshot, [sid], require_full=True)
    assert expected in failures[sid]
