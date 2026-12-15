"""Arm64 Restonic 1.0.1 controls, unsolicited parser vectors and link ownership."""

import asyncio
from collections import defaultdict
from dataclasses import replace
from pathlib import Path

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.restonic import build

_BT = "-0000-1000-8000-00805f9b34fb"
_NUS = "-b5a3-f393-e0a9-e50e24dcca9e"
_ROUTES = {
    "box15": ("P1", "0000ffe9" + _BT, "0000ffe4" + _BT, True),
    "box1220": ("P2", "00001001" + _BT, "00001002" + _BT, False),
    "box24": ("P3", "6e400002" + _NUS, "6e400003" + _NUS, True),
}
_COMMON = {
    "flatPosition",
    "headUp",
    "headDown",
    "footUp",
    "footDown",
    "zeroGravity",
    "underbedLighting",
}
_EXTRA = {
    "lumbarUp",
    "lumbarDown",
    "massageSwitch",
    "massageTimer",
    "headStrengthAdd",
    "footStrengthAdd",
    "waveAdd",
}
_CONTROLS = {
    "prime": _COMMON | {"m1", "anti"},
    "lombar": _COMMON | _EXTRA | {"m1", "lounge"},
    "infinity": _COMMON | _EXTRA | {"neckTiltUp", "neckTiltDown", "tv"},
}


def test_receiver_requires_the_selected_endpoints_and_an_unbroken_press() -> None:
    _, layout = wire_inputs.case("restonic:box1220:lombar")
    route = Route("restonic", "box1220", "renamed", layout, {"product_type": "lombar"})
    _, tx, rx, _ = _ROUTES["box1220"]
    assert build(replace(route, layout={**layout, "services": {"wrong": [tx, rx]}})) is None
    assert (
        build(replace(route, layout={**layout, "properties": {tx: ["write"], rx: ["notify"]}}))
        is None
    )
    assert build(replace(route, variant="box24")) is None
    recipe = build(route)
    assert recipe is not None
    bed = recipe.bed

    def send(action: str, uuid: str, value: str = "", at: int = 0) -> None:
        bed.respond(
            action, uuid, bytes.fromhex(value), at, lambda *_: pytest.fail("BOX1220 report")
        )

    with pytest.raises(ValueError, match="Unexpected"):
        send("write", tx, "a55add00002002")
    send("subscribe", rx)
    for invalid in ("a55a7c00002063", "a55adc00002002"):  # Prime-only anti, damaged checksum
        with pytest.raises(ValueError, match="unavailable"):
            send("write", tx, invalid)
    send("write", tx, "05020000001000")  # BOX1220 falls back to the raw lumbar frame.
    with pytest.raises(ValueError, match="200 ms"):
        send("write", tx, "05020000001000", 199)
    with pytest.raises(ValueError, match="200 ms"):
        send("write", tx, "a55add00002002", 200)
    for when in (200, 400):
        with pytest.raises(ValueError, match="incomplete"):
            send("before", "-", at=when)
        send("write", tx, "a55adf00002000", when)
    send("before", "-", at=407)
    detail = "Contract Test Bed does not support that Restonic memory."
    assert bed.intended("recall_memory_1", "ServiceValidationError", detail, declared=True) is None
    infinity = build(replace(route, entry_data={"product_type": "infinity"}))
    assert infinity is not None
    assert (
        infinity.bed.intended(
            "recall_memory_1", "ServiceValidationError", detail + "?", declared=True
        )
        is None
    )
    assert (
        infinity.bed.intended(
            "preset_tv",
            "ServiceValidationError",
            "Contract Test Bed does not support the TV preset.",
            declared=False,
        )
        is None
    )


@pytest.mark.parametrize("instant", [0, 1])
def test_all_frozen_controls_by_layout_and_both_lease_endings(instant: int) -> None:
    snapshot = wire_store.load(family="restonic")
    vectors = wire_contract.read_json(Path(__file__).parent / "fixtures/restonic/frames.json")
    checked = set()
    for case in snapshot["scenarios"].values():
        wire_store.require_full(case)
        info = case["info"]
        branch = info["setup"]["protocol_variant"]
        product = info["setup"]["entry_data"]["product_type"]
        checked.add((branch, product))
        column, writer, notifier, response = _ROUTES[branch]
        assert info["time_controls"] == []
        rows = dict(
            wire_contract.ordered(case["commands"], info["second"]["commands"] if instant else {})
        )
        run = wire_contract.timeline(case, snapshot["chars"], instant)
        frames: defaultdict[str, list[tuple[int, str]]] = defaultdict(list)
        subscribed = []
        for index, op in enumerate(run.operations, 1):
            if op.kind == "notify":
                assert op.characteristic == notifier
                subscribed.append((index, op.command))
            else:
                assert op.kind is response and op.characteristic == writer
                frames[op.command].append((op.at_ms - rows[op.command]["at_ms"], op.payload.hex()))
        assert subscribed[0] == (1, "connect")
        literal = {action: data[column].replace(" ", "") for action, data in vectors.items()}
        stop = literal["stop"]
        assert frames["stop_all"] == [(0, stop), (200, stop)]
        for action, value in literal.items():
            if action == "stop":
                continue
            name = "hold_" + action
            if action not in _CONTROLS[product]:
                assert name not in rows
                continue
            assert rows[name]["status"] == "ok"
            assert frames[name] == [(t, value) for t in range(0, 1000, 200)] + [
                (1000, stop),
                (1200, stop),
            ]
        for name, end in (("lease:expire", 2000), ("lease:stop", 1475)):
            row = rows[name]
            call = row["call"]
            assert (call["mode"], call["duration_ms"], call["renew_after_ms"]) == (
                "stream",
                1250,
                750,
            )
            assert call["move"]["action"] == "timed_move"
            active = [(t, literal["headDown"]) for t in range(0, end, 200)]
            assert (row["ended_ms"], row["before_release"]) == (end, len(active))
            assert frames[name] == active + [(end, stop), (end + 200, stop)]
        assert rows["memory_program_1"]["intended"] and not frames["memory_program_1"]
        if product != "infinity":
            assert len(subscribed) == 1
            m1 = literal["m1"]
            assert frames["memory_recall_1"] == [(0, m1), (200, stop), (400, stop)]
            recalled = frames["recall_memory_1"]
            # Here the refresh at the deadline settles before STOP.
            assert recalled == [(t, m1) for t in range(0, 1001, 200)] + [(1007, stop), (1207, stop)]
            continue

        for name, mode in (("memory_recall_1", "tap"), ("recall_memory_1", "hold")):
            assert rows[name]["intended"] == f"E-UI: Infinity has no M1 control to {mode}."
            assert not frames[name]
        assert frames["preset_tv"] == [(0, literal["tv"]), (200, stop), (400, stop)]
        assert frames["cover:neck_open"][0] == (0, literal["neckTiltUp"])
        assert len(subscribed) == 2
        index, name = subscribed[1]
        assert name == "reconnect:fault:link_loss" and rows[name]["call"]["first_handle"] == 257
        loss = rows["fault:link_loss"]
        assert loss["intended"] and loss["elapsed_ms"] == 200
        assert frames["fault:link_loss"] == [(0, literal["headUp"])]
        assert frames["after_reconnect:head_up"] == [
            (0, literal["headUp"]),
            (200, literal["headUp"]),
            (400, literal["headUp"]),
            (450, stop),
            (650, stop),
        ]
        _check_reports(run, branch, notifier, index, loss["at_ms"])
    assert checked == {(b, p) for b in _ROUTES for p in _CONTROLS}
    assert set(vectors) == set.union(*_CONTROLS.values()) | {"stop"}


def _check_reports(
    run: wire_contract.Timeline, branch: str, notifier: str, reconnected: int, start: int
) -> None:
    drop = [start + 155, "before:fault:link_loss", "disconnect", "-", "", "link_loss"]
    if branch == "box1220":
        assert run.device == [drop] and not run.published
        return
    if branch == "box15":
        initial = ["ed800001020304", "00000000000000060300000000003200"]
        samples = ["f4fe160000000000000000", "030600000000000021001e00"]
        first = {"2b": 1, "33": 2, "3b": 4, "43": 3}
        second = {**first, "b": 2, "13": 3, "1b": 2, "23": 3}
        # The prefix alone must leave the previous diagnostic intact.
        updated = [second, {**first, "b": 1, "13": 2, "1b": 3, "23": 30}]
    else:
        initial = ["a50c000001050203", "a50b0e002100030306"]
        samples = ["a50b0e002f00030306"]
        first = {"2b": 2, "33": 3, "3b": 17, "43": 1}
        second = {**first, "b": 0, "13": 2, "1b": 3, "23": 2}
        updated = [{**second, "b": 7}]  # E-P24 divides the low nibble by two.
    assert run.operations[2].command == "head_up" and run.operations[2].at_ms == 200
    assert run.device == [
        *([0, 1, "notify", notifier, frame, 0] for frame in initial),
        *([207, 3, "notify", notifier, frame, 0] for frame in samples),
        drop,
        *([start + 200, reconnected, "notify", notifier, frame, 1] for frame in initial),
    ]
    publications = [
        [event[0], i, "diagnostic", "received"]
        for i, event in enumerate(run.device, 1)
        if event[2] == "notify"
    ]
    assert [row[:4] for row in run.published] == publications
    assert [row[4] for row in run.published] == [first, second, *updated, first, second]


def test_replay_detects_a_stale_refresh_sample() -> None:
    snapshot = wire_store.load(family="restonic")
    sid = "restonic:box24:infinity"
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire_snapshot.replay(snapshot, [sid], require_full=True)) == {}
        events = snapshot["scenarios"][sid]["info"]["device"]
        events[2][4] = events[1][4]
        failure = runner.run(wire_snapshot.replay(snapshot, [sid], require_full=True))
        assert "published" in failure[sid]
