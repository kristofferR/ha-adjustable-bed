"""PV20 pump controls, ordinary status replies and per-link subscriptions."""

from __future__ import annotations

from collections import defaultdict

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.smart_zone_bed import SmartZoneBed, build
from tests.smart_zone_bed_vectors import RX, TX

_FAMILY = "smart_zone_bed"
_SIX = "smart_zone_bed:6ZONE"
_I = "smart_zone_bed:iZONE"
_SERVICE = "0000ffe0-0000-1000-8000-00805f9b34fb"
_WRITE = "0000ffe1-0000-1000-8000-00805f9b34fb"
_NOTIFY = "0000ffe2-0000-1000-8000-00805f9b34fb"
_POLL = b"R>SP\n"
_STOP = b"C>STOPN\n"
_ZONES = {
    _FAMILY: ("left", "right"),
    _I: ("left_lumbar", "right_lumbar"),
    _SIX: ("left_head_feet", "left_lumbar", "right_head_feet", "right_lumbar"),
}


def test_selected_service_writer_and_notifier() -> None:
    scenario, layout = wire_inputs.case(_I)
    route = Route(_FAMILY, None, "unrelated-label", layout, scenario.entry_data)
    props = layout["properties"] = {"*": ["notify"], _WRITE: ["write"]}
    recipe = build(route)
    assert recipe and isinstance(recipe.bed, SmartZoneBed)
    bed = recipe.bed
    assert bed.notifiers == (_NOTIFY,)
    props[_NOTIFY] = []
    assert build(route) is None
    props[_WRITE] = ["write-without-response", "notify"]
    assert build(route)
    props[_WRITE] = []
    assert build(route) is None
    del layout["properties"]
    assert build(route)
    layout["services"] = {_NOTIFY: [_WRITE, _NOTIFY]}
    assert build(route) is None

    def silent(*_: object) -> None:
        pytest.fail("unexpected notification")

    with pytest.raises(ValueError, match="FFE0"):
        bed.respond_gatt("subscribe", _WRITE, _NOTIFY, b"", 0, silent)
    with pytest.raises(ValueError, match="GATT"):
        bed.respond("write", _WRITE, _POLL, 0, silent)
    bed.respond("subscribe", _NOTIFY, b"", 0, silent)
    with pytest.raises(ValueError, match="GATT"):
        bed.respond("write", _NOTIFY, _POLL, 0, silent)
    for invalid in (b"C>FILL>2\n", b"C>ESCAPE>1\n", b"C>MEM_S>C0\n", b"C>STOPN\r\n"):
        with pytest.raises(ValueError, match="PV20"):
            bed.respond("write", _WRITE, invalid, 10, silent)
    bed.respond("write", _WRITE, b"C>FILL>1\n", 20, silent)
    with pytest.raises(ValueError, match="without STOPN"):
        bed.respond("before", "-", b"", 420, silent)
    with pytest.raises(ValueError, match="before STOPN"):
        bed.respond("write", _WRITE, b"C>MEMORY>0\n", 420, silent)
    bed.respond("write", _WRITE, _STOP, 420, silent)
    bed.respond("before", "-", b"", 420, silent)


def test_memory_and_chamber_selectors_have_different_scope() -> None:
    bed = SmartZoneBed("6ZONE", (_NOTIFY, _WRITE), _NOTIFY)
    messages: list[bytes] = []

    def notify(uuid: str, data: bytes) -> None:
        assert uuid == _NOTIFY
        messages.append(data)

    with pytest.raises(ValueError, match="subscription order"):
        bed.respond("subscribe", _WRITE, b"", 0, notify)
    for uuid in (_NOTIFY, _WRITE):
        bed.respond("subscribe", uuid, b"", 0, notify)
    for invalid in (b"C>MEMORY>1\n", b"C>EXCAPE>C1\n", b"C>FILL>C2\n"):
        with pytest.raises(ValueError, match="side selector"):
            bed.respond("write", _WRITE, invalid, 0, notify)
    for frame in (b"C>MEM_S>C1\n", b"C>FILL>C1\n", _POLL, b"C>MEMORY>C1\n", _POLL):
        bed.respond("write", _WRITE, frame, 10, notify)
    assert messages == [b"RBD>SP>04803C1E202D2D23242122\n", b"RBD>SP>048C3C1E20212223242122\n"]


@pytest.mark.parametrize("instant", (0, 1))
def test_app_command_vectors(instant: int) -> None:
    snapshot = wire_store.load(family=_FAMILY)
    frames = {
        op.payload
        for case in snapshot["scenarios"].values()
        for op in wire_contract.timeline(case, snapshot["chars"], instant).operations
        if op.kind is False
    }
    # TPCH selects part of the app's screen. HA uses named chambers directly.
    assert frames == {frame for _, _, verb, _, frame in TX if verb != "SELECT"}


def _pressure_samples(sid: str, run: wire_contract.Timeline) -> dict[str, list[dict]]:
    source, subscription = (_WRITE, 1) if sid == _I else (_NOTIFY, 0)
    samples: dict[str, list[dict]] = defaultdict(list)
    pending = b""
    for n, (at, trigger, kind, uuid, payload, sub) in enumerate(run.device, 1):
        if kind == "disconnect":
            continue
        op = run.operations[trigger - 1]
        assert op.payload == _POLL and at == op.at_ms + 7
        assert (uuid, sub) == (
            source,
            2 if op.command.startswith("after_reconnect") else subscription,
        )
        states = {
            key.removeprefix("smart_zone_bed_"): value
            for t, ordinal, event, key, value in run.published
            if (t, ordinal, event) == (at, n, "state")
        }
        pending += bytes.fromhex(payload)
        if pending.endswith(b"\n"):
            samples[op.command].append(states)
            pending = b""
        else:
            assert not states
    assert not pending
    initial = dict(RX)["RX-RBD-SP" if sid == _SIX else "RX-RET-SP"]
    assert [bytes.fromhex(row[4]) for row in run.device[: len(initial)]] == list(initial)
    return samples


@pytest.mark.parametrize("sid", _ZONES)
@pytest.mark.parametrize("instant", (0, 1))
def test_per_chamber_press_poll_release_and_side_memory(sid: str, instant: int) -> None:
    snapshot = wire_store.load(family=_FAMILY)
    case = snapshot["scenarios"][sid]
    info = case["info"]
    overlay = info["second"] if instant else {}
    rows = dict(wire_contract.ordered(case["commands"], overlay.get("commands", {})))
    run = wire_contract.timeline(case, snapshot["chars"], instant)
    assert info["setup"]["gatt"]["services"] == [[_SERVICE, [_WRITE, _NOTIFY]]]
    assert info["receiver"] == "model" and not info.get("gaps") and not info["time_controls"]
    assert not overlay.get("interrupted_writes", info.get("interrupted_writes"))
    assert [op.characteristic for op in run.operations if op.command == "connect"] == [
        _NOTIFY,
        _WRITE,
    ]
    writes: dict[str, list[tuple[int, bytes]]] = defaultdict(list)
    for op in run.operations:
        if op.kind == "notify":
            assert op.command in ("connect", "reconnect:fault:link_loss")
        else:
            assert op.characteristic == _WRITE and op.kind is False
            writes[op.command].append((op.at_ms - rows[op.command]["at_ms"], op.payload))
    assert writes["async_refresh_diagnostics"] == [(0, _POLL)]
    for index, zone in enumerate(_ZONES[sid]):
        for direction, verb in (("increase", "FILL"), ("decrease", "EXCAPE")):
            start = f"C>{verb}>{index}\n".encode()
            control = f"{direction}_{zone}_pressure"
            assert writes[f"button:smart_zone_bed_{control}"] == [(0, start), (400, _STOP)]
            assert writes[f"hold_{control}"] == [
                (0, start),
                (400, _POLL),
                (800, _POLL),
                (1000, _STOP),
            ]
    for side, index in (("left", 0), ("right", 1)):
        token = f"C{index}" if sid == _SIX else str(index)
        for key, verb in (("auto_fill", "FILL"), ("recall", "MEMORY"), ("save", "MEM_S")):
            assert writes[f"button:smart_zone_bed_{key}_{side}"] == [
                (0, f"C>{verb}>{token}\n".encode())
            ]
    for key in ("head_up", "preset_flat", "memory_recall_1", "memory_program_1"):
        assert rows[key]["intended"] and rows[key]["error"] == "ServiceValidationError"
        assert not writes[key]
    assert not writes["stop_all"] and not writes["button:release_held_control"]

    samples = _pressure_samples(sid, run)
    first = samples["async_refresh_diagnostics"][0]
    assert [first[f"{zone}_pressure"] for zone in _ZONES[sid]] == [50, 53, 55, 56][
        : len(_ZONES[sid])
    ]
    assert first["pump_activity"] == "idle"

    right = f"{_ZONES[sid][-1]}_pressure"
    down = b"C>EXCAPE>3\n" if sid == _SIX else b"C>EXCAPE>1\n"
    for end, ms, levels in (
        ("expire", 2000, [60, 56, 53, 50] if sid == _SIX else [55, 51, 48, 45]),
        ("stop", 1375, [43, 40, 36] if sid == _SIX else [38, 35, 31]),
    ):
        name = f"lease:{end}"
        call = rows[name]["call"]
        assert (call["mode"], call["duration_ms"], call["renew_after_ms"]) == ("latched", 1200, 800)
        assert rows[name]["ended_ms"] == ms and rows[name]["before_release"] == len(levels) + 1
        assert writes[name] == [(0, down), *((t, _POLL) for t in range(400, ms, 400)), (ms, _STOP)]
        assert [state[right] for state in samples[name]] == levels
        assert all(state["pump_activity"] == "deflating" for state in samples[name])
    released = samples["pressure:released"][0]
    assert released["pump_activity"] == "idle"
    assert released[right] == (36 if sid == _SIX else 31)
    assert writes["memory:readback"] == [
        (0, b"C>MEMORY>C1\n" if sid == _SIX else b"C>MEMORY>1\n"),
        (7, _POLL),
    ]
    recalled = samples["memory:readback"][0]
    assert recalled[right] == (63 if sid == _SIX else 58)
    target = _ZONES[sid][len(_ZONES[sid]) // 2] + "_memory_target"
    assert recalled[target] == (61 if sid == _SIX else 58)
    if sid == _SIX:
        fault = rows["fault:link_loss"]
        assert fault["intended"] and fault["elapsed_ms"] == 400
        assert writes["fault:link_loss"] == [(0, down)]
        assert [
            fault["at_ms"] + 250,
            "before:fault:link_loss",
            "disconnect",
            "-",
            "",
            "link_loss",
        ] in run.device
        assert rows["reconnect:fault:link_loss"]["handles"] == [[258, _WRITE], [259, _NOTIFY]]
        assert writes["after_reconnect:pressure"] == [
            (0, down),
            (400, _POLL),
            (800, _POLL),
            (1000, _STOP),
        ]
        assert [state[right] for state in samples["after_reconnect:pressure"]] == [58, 55]


async def test_replay_catches_a_stale_valid_pressure_report() -> None:
    snapshot = wire_store.load(family=_FAMILY)
    case = snapshot["scenarios"][_SIX]
    run = wire_contract.timeline(case, snapshot["chars"], 0)
    reports = [
        event
        for event in case["info"]["device"]
        if event[2] == "notify" and run.operations[event[1] - 1].command == "lease:expire"
    ]
    reports[1][4] = reports[0][4]
    failures = await wire_snapshot.replay(snapshot, [_SIX], require_full=True)
    assert "published at" in failures[_SIX]
