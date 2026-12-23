"""Rize Home's two screens, shared voice controls and corrected massage callbacks."""

import asyncio
from collections import defaultdict

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.rize_home import build
from tests.rize_home_vectors import ACTIONS, FRAMES, VECTORS

_SERVICE = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_REMEDY = "rize_home:remedy_iii"
_CONTEMPO = "rize_home:contempo_iv"
_RECONNECT = "reconnect:fault:link_loss"
_QUERY = "00b0"
_STOP = "050200000000"
_SPEAK = "05020000000300"
_HEAD = "050200000001"
# Initial parser vector, then synthetic reports after start, foot-only and held changes.
_REPORTS = {
    "rize_home": (
        "a50b0e000000000000",
        "a50b0e000258000202",
        "a50b0e000258000204",
        "a50b0e000258000406",
    ),
    _REMEDY: (
        "a50b0e000259000305",
        "a50b0e000258000305",
        "a50b0e000258000307",
        "a50b0e000258000509",
    ),
    _CONTEMPO: (
        "a50b0e000599020301",
        "a50b0e000299040301",
        "a50b0e000299040302",
        "a50b0e000299040402",
    ),
}

type Writes = dict[str, list[tuple[int, str]]]


def _burst(frame: str, start: int = 0, count: int = 3) -> list[tuple[int, str]]:
    return [(start + i * 200, frame) for i in range(count)]


@pytest.mark.parametrize("sid", _REPORTS)
@pytest.mark.parametrize("instant", (0, 1))
def test_gestures_and_feedback(sid: str, instant: int) -> None:
    snapshot = wire_store.load(family="rize_home")
    case = snapshot["scenarios"][sid]
    info = case["info"]
    delta = info["second"] if instant else {}
    rows = dict(wire_contract.ordered(case["commands"], delta.get("commands", {})))
    stream = wire_contract.timeline(case, snapshot["chars"], instant)
    assert info["receiver"] == "model" and info["time_controls"] == []
    assert info["setup"]["gatt"]["services"] == [[_SERVICE, [_TX, _RX]]]
    writes: Writes = defaultdict(list)
    subscriptions = []
    for op in stream.operations:
        at = op.at_ms - rows[op.command]["at_ms"]
        if op.kind in ("notify", "unnotify"):
            assert op.characteristic == _RX
            subscriptions.append((op.command, at, op.kind))
        else:
            assert op.kind is False and op.characteristic == _TX
            writes[op.command].append((at, op.payload.hex()))
    assert subscriptions == [
        ("connect", 350, "notify"),
        (_RECONNECT, 350, "notify"),
        ("session:unsubscribe", 0, "unnotify"),
    ]
    assert writes["connect"] == writes[_RECONNECT] == _burst(_QUERY, 350)
    assert writes["back_up"] == writes["after_reconnect:move"] == _burst(_HEAD) + _burst(_STOP, 600)
    assert writes["cover:back_open"] == _burst(_HEAD) + _burst(_SPEAK, 600)
    assert writes["stop_all"] == _burst(_STOP)
    _check_products(sid, rows, writes)
    _check_leases(rows, writes)
    _check_reports(sid, rows, writes, stream)
    fault = rows["fault:link_loss"]
    assert fault["intended"] and fault["elapsed_ms"] == 207
    assert writes["fault:link_loss"] == _burst(_HEAD, count=2)
    interrupted = delta.get("interrupted_writes", info["interrupted_writes"])
    ((ordinal, at),) = interrupted
    assert stream.operations[ordinal - 1] == (
        fault["at_ms"] + 200,
        "fault:link_loss",
        _TX,
        False,
        bytes.fromhex(_HEAD),
    )
    assert at == rows[_RECONNECT]["at_ms"] == fault["at_ms"] + 207
    assert rows[_RECONNECT]["handles"] == [[258, _TX], [259, _RX]]


def _check_products(sid: str, rows: dict, writes: Writes) -> None:
    contempo = sid == _CONTEMPO
    assert {p for run in writes.values() for _, p in run} == (
        FRAMES if contempo else FRAMES - {"05021000000000"}
    )
    rejected = (
        {
            "memory_program_1",
            "memory_recall_1",
            "preset_reading",
            "massage_intensity_up",
            "massage_intensity_down",
        }
        if contempo
        else {
            "head_up",
            "head_down",
            "massage_head_up",
            "massage_head_down",
            "massage_foot_up",
            "massage_foot_down",
            "massage_mode_step",
        }
    )
    assert {key for key, row in rows.items() if row.get("intended")} == rejected | {
        "fault:link_loss"
    }
    assert rejected.isdisjoint(writes)
    # All 28 voice actions are common, including keys missing from one screen.
    for vector in VECTORS:
        key = ACTIONS[vector["method"]]
        if (
            key in {"massage_mode", "massage_timer", "massage_toggle", "reset_memories", "query"}
            or vector["id"] == "stopCommand-1"
        ):
            continue
        frame = vector["expected_bytes"].replace(" ", "")
        count = 30 if key.startswith("motion_") else 3
        release = (
            _burst(_SPEAK, 600) if key.startswith(("head_", "foot_", "lumbar_", "elevate_")) else []
        )
        assert writes[f"button:rize_home_voice_{key}"] == _burst(frame, count=count) + release

    saves = {"leisure": "050200004000", "zero_g": "050200001000", "anti_snore": "050200008000"}
    # A short button recall shares the voice request bytes but adds three STOPs.
    for key in ("zero_g", "anti_snore"):
        assert writes[f"preset_{key}"] == _burst(saves[key]) + _burst(_STOP, 600)
    assert writes["preset_flat"] == _burst("050208000000") + _burst(_STOP, 600)
    # The plan switches source before the remaining preset calls.
    assert writes["preset_lounge"] == _burst(saves["leisure"]) + _burst(_SPEAK, 407)
    if contempo:
        assert writes["head_up"] == _burst("050240000000") + _burst(_STOP, 600)
        assert writes["massage_mode_step"] == _burst("05021000000000") + _burst(
            _SPEAK, 607, 2
        ) + _burst(_QUERY, 907)
    else:
        saves.update(memory="050200010000", reading="050200002000")
        assert writes["memory_recall_1"] == _burst(saves["memory"]) + _burst(_STOP, 600)
        assert writes["preset_reading"] == _burst(saves["reading"]) + _burst(_SPEAK, 407)
    assert {key for key in rows if key.startswith("save:")} == {f"save:{key}" for key in saves}
    for key, frame in saves.items():
        # Speech is sticky and only changes the release: a save still holds its recall.
        assert writes[f"button:rize_home_save_{key}"] == _burst(frame, count=30) + _burst(
            _SPEAK, 6000
        )
        assert writes[f"save:{key}"] == _burst(frame, count=30) + _burst(_STOP, 6000)
    assert writes["button:rize_home_reset_memories"] == _burst("050208001000", count=30) + _burst(
        _SPEAK, 6000
    )
    assert writes["button:rize_home_timer"] == _burst("05020000020000") + _burst(
        _SPEAK, 607, 2
    ) + _burst(_QUERY, 907)


def _check_leases(rows: dict, writes: Writes) -> None:
    for end, deadline, presses, release in (
        # A refresh at expiry completes before cleanup. Explicit STOP adds its own burst.
        ("expire", 2000, 11, _burst(_STOP, 2007)),
        ("stop", 1375, 7, _burst(_STOP, 1375) + _burst(_STOP, 1782)),
    ):
        name = f"lease:{end}"
        row = rows[name]
        call = row["call"]
        assert (call["mode"], call["duration_ms"], call["renew_after_ms"]) == ("stream", 1200, 800)
        assert (row["status"], row["ended_ms"], row["before_release"]) == ("ok", deadline, presses)
        assert writes[name] == _burst(_HEAD, count=presses) + release


def _check_reports(sid: str, rows: dict, writes: Writes, stream: wire_contract.Timeline) -> None:
    contempo = sid == _CONTEMPO
    key = "05020000080000" if contempo else "050200000c0000"
    polls = (1500, 1700, 1900) if contempo else (1500, 1600, 1800, 2000)
    assert writes["massage:start"] == _burst("05020000010000") + _burst(_STOP, 800, 2) + _burst(
        _QUERY, 1100
    )
    assert writes["massage:poll"] == (
        _burst(key, count=8)
        + [(t, _QUERY) for t in polls]
        + _burst(_STOP, 2400, 2)
        + _burst(_QUERY, 2700)
    )
    assert writes["massage:foot"] == _burst("05020000040000") + _burst(_QUERY, 407)
    queries = {i: op for i, op in enumerate(stream.operations, 1) if op.payload.hex() == _QUERY}
    reports: dict[str, list[str]] = defaultdict(list)
    losses = []
    ignored = []
    for event, item in enumerate(stream.device, 1):
        at, trigger, kind, uuid, data, index = item
        if kind == "disconnect":
            losses.append(item)
            continue
        op = queries[trigger]
        assert (kind, uuid, at, index) == ("notify", _RX, op.at_ms + 7, len(losses))
        if data in ("a50b", "a50b0e", "a40b0e000000000000"):
            assert op.command == "connect"
            assert not any(row[1] == event for row in stream.published)
            ignored.append(data)
            continue
        del queries[trigger]
        reports[op.command].append(data)
        raw = bytes.fromhex(data)
        assert len(raw) == 9 and raw[:3].hex() == "a50b0e"
        timer = raw[4] // 2 if contempo else (int.from_bytes(raw[4:6], "big") + 599) // 600
        expected = {
            "timer_index": timer,
            "active": timer != 0,
            "combined_intensity": None if contempo else (raw[7] + 1) // 2,
            "head_intensity": raw[7] if contempo else None,
            "foot_intensity": raw[8] if contempo else None,
            "mode": raw[6] if contempo else None,
        }
        state = {
            k.removeprefix("rize_home_"): v
            for t, source, category, k, v in stream.published
            if (t, source, category) == (at, event, "state") and k != "rize_home_source"
        }
        assert wire_contract.same_json(state, expected)
    assert not queries
    assert ignored == {_REMEDY: ["a40b0e000000000000"], _CONTEMPO: ["a50b", "a50b0e"]}.get(sid, [])
    initial, start, foot, poll = _REPORTS[sid]
    assert reports["connect"] == [initial] * 3
    assert reports["massage:start"] == [start] * 3
    assert reports["massage:foot"] == [foot] * 3
    assert reports["massage:poll"] == [poll] * (len(polls) + 3)
    assert reports[_RECONNECT] == [poll] * 3
    assert losses == [
        [
            rows["fault:link_loss"]["at_ms"] + 203,
            "before:fault:link_loss",
            "disconnect",
            "-",
            "",
            "link_loss",
        ]
    ]
    assert all(category == "state" for _, _, category, _, _ in stream.published)
    for when in (losses[0][0], rows["session:unsubscribe"]["at_ms"]):
        assert [
            v for t, _, _, k, v in stream.published if t == when and k != "rize_home_source"
        ] == [None] * 6


@pytest.mark.parametrize("role", ("service", "write", "notify"))
async def test_wrong_uart_roles_refuse_without_traffic(role: str) -> None:
    scenario, layout = wire_inputs.case(_REMEDY)
    if role == "service":
        layout["services"][_TX] = layout["services"].pop(_SERVICE)
    elif role == "write":
        layout["properties"][_TX] = ["write"]
    else:
        layout["properties"][_RX] = ["read"]
    assert build(Route("rize_home", "remedy_iii", "renamed", layout, {})) is None
    recorder = wire_snapshot.Recorder(wire_snapshot.FakeClock())
    controller = await wire_snapshot._build(
        scenario, wire_snapshot.FakeClient(recorder, layout, {})
    )
    with pytest.raises(
        ValueError, match="Rize Home requires its exact UART write and notification roles"
    ):
        await controller.async_discover_capabilities()
    assert not recorder.events


def test_contempo_mode_step_stays_within_the_report_byte() -> None:
    _, layout = wire_inputs.case(_CONTEMPO)
    initial = "a50b0e000599fe0301"
    recipe = build(Route("rize_home", "contempo_iv", "renamed", layout, {}, {"massage": initial}))
    assert recipe is not None
    replies: list[str] = []

    def notify(uuid: str, data: bytes) -> None:
        assert uuid == _RX
        replies.append(data.hex())

    recipe.bed.respond("subscribe", _RX, b"", 0, notify)
    mode = "05021000000000"
    for tick, frame in enumerate((_QUERY, mode, _QUERY, mode, _QUERY)):
        recipe.bed.respond("write", _TX, bytes.fromhex(frame), tick * 200, notify)
    assert replies == [initial, "a50b0e000599ff0301", "a50b0e000599ff0301"]


def test_unreleased_movement_cannot_be_hidden_by_later_commands() -> None:
    _, layout = wire_inputs.case(_REMEDY)
    recipe = build(Route("rize_home", "remedy_iii", "renamed", layout, {}))
    assert recipe is not None
    bed = recipe.bed

    def write(frame: str, at: int) -> None:
        bed.respond("write", _TX, bytes.fromhex(frame), at, lambda *_: None)

    with pytest.raises(ValueError, match="GATT"):
        write(_QUERY, 0)
    bed.respond("subscribe", _RX, b"", 1, lambda *_: None)
    write(_QUERY, 2)
    with pytest.raises(ValueError, match="Unknown"):
        write(_HEAD + "00", 3)
    with pytest.raises(ValueError, match="Unknown"):
        write("05021000000000", 4)
    write(_HEAD, 10)
    with pytest.raises(ValueError, match="same key"):
        write(_QUERY, 210)
    for time in (210, 410, 610):
        with pytest.raises(ValueError, match="without its STOP"):
            bed.respond("before", "-", b"", time, lambda *_: None)
        write(_STOP, time)
    bed.respond("before", "-", b"", 617, lambda *_: None)
    detail = "Control is not available on this Rize Home route"
    assert bed.intended("head_up", "ValueError", detail, declared=False)
    assert not bed.intended("head_up", "ValueError", detail, declared=True)
    assert not bed.intended("head_up", "ValueError", "changed", declared=False)
    assert not bed.intended("back_up", "ValueError", detail, declared=False)
    assert not bed.intended("memory_recall_1", "ValueError", detail, declared=False)


def test_replay_detects_stale_contempo_foot_feedback() -> None:
    snapshot = wire_store.load(family="rize_home")
    case = snapshot["scenarios"][_CONTEMPO]
    stream = wire_contract.timeline(case, snapshot["chars"], 0)
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire_snapshot.replay(snapshot, [_CONTEMPO], require_full=True)) == {}
        report = next(
            row
            for row in case["info"]["device"]
            if row[2] == "notify" and stream.operations[row[1] - 1].command == "massage:foot"
        )
        report[4] = _REPORTS[_CONTEMPO][1]
        failures = runner.run(wire_snapshot.replay(snapshot, [_CONTEMPO], require_full=True))
        assert "published" in failures[_CONTEMPO]
