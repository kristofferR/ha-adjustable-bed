"""The four remote apps' traffic in the wire snapshot, checked against their reports."""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

import pytest

from scripts import wire_contract, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.relax_remote import Enwo, Remote, build

FAMILY = "relax_remote"
SERVICE = "6e403587-b5a3-f393-e0a9-e50e24dcca9e"
TX = "6e403588-b5a3-f393-e0a9-e50e24dcca9e"
RX = "6e403589-b5a3-f393-e0a9-e50e24dcca9e"
REPORTS = json.loads((Path(__file__).parent / "fixtures/relax_remote.json").read_text())


def _no_reply(_uuid: str, _data: bytes) -> None:
    pytest.fail("unexpected reply")


def _bed(app: str, number: str, *frames: tuple[int, str]) -> Remote:
    bed = Enwo(number) if app == "enwo" else Remote(app, number)
    if app != "gerbrsi":
        bed.respond("subscribe", RX, b"", 0, lambda _uuid, _data: None)
    for at, frame in frames:
        bed.respond("write", TX, bytes.fromhex(frame), at, _no_reply)
    return bed


@pytest.mark.parametrize(
    ("app", "number", "frames", "error"),
    [
        # RMT-Relax waits 120 ms after a release and never repeats a press.
        ("rmt_relax", "2", [(0, "0101010100000000"), (100, "0201000100000000")], "release"),
        ("rmt_relax", "2", [(0, "0101010100000000"), (100, "0201010100000000")], "refresh"),
        # CHEERS Z repeats every 100 ms with one serial and stops every motor.
        ("cheers_relax", "2", [(0, "0201010100000000"), (90, "0201010100000000")], "refresh"),
        ("cheers_relax", "2", [(0, "0201010100000000"), (100, "0301000100000000")], "release"),
        ("cheers_relax", "2", [(0, "0101010100000000")], "press|command"),
        # GERBRSI sends the motor's own stop three times, 20 ms apart.
        ("gerbrsi", "2", [(0, "0201010100000000"), (100, "0301010000000000")], "release"),
        (
            "gerbrsi",
            "2",
            [(0, "0201010100000000"), (100, "0301000100000000"), (130, "0401000100000000")],
            "20 ms",
        ),
        ("gerbrsi", "2", [(0, "0101010100000000")], "serial"),
        ("gerbrsi", "2", [(0, "0201030300000000")], "no command"),
        ("gerbrsi", "100", [(0, "0201010500ff00ff")], "channel"),
        # Enwo's tapped Down needs its KEEP frames, its strengths have own codes,
        # and Light off repeats the color.
        ("enwo", "314", [(0, "0201110100000000"), (20, "0301030000000000")], "KEEP"),
        ("enwo", "314", [(0, "0201010100000000"), (50, "0301030000000000")], "KEEP"),
        ("enwo", "314", [(0, "0201010258020000"), (120, "0301110205000000")], "strength"),
        ("enwo", "314", [(0, "0201010258020000"), (100, "0301160200000000")], "too soon"),
        ("enwo", "318", [(0, "0201010500000000"), (9, "0301000580ffffff")], "repeats"),
        ("enwo", "318", [(0, "000301111e000000")], "unsupported setting"),
        ("enwo", "314", [(0, "02011304100e0000")], "no command"),
        ("enwo", "316", [(0, "0201000200000000")], "no command"),
        ("enwo", "1200", [(0, "0201010000000000")], "no command"),
        ("enwo", "1200", [(100, "0204010300000000")], "left, then right"),
        ("enwo", "1200", [(200, "0204210300000000")], "left, then right"),
    ],
)
def test_the_receiver_rejects_what_its_app_never_sends(app, number, frames, error) -> None:
    with pytest.raises(ValueError, match=error):
        _bed(app, number, *frames)


@pytest.mark.parametrize(
    ("app", "frames"),
    [
        ("rmt_relax", [(0, "0101010100000000")]),
        ("gerbrsi", [(0, "0201010100000000"), (100, "0301000100000000")]),
        ("gerbrsi", [(0, "02011004100e0000")]),
        ("gerbrsi", [(0, "000301110a000000")]),
        ("enwo", [(0, "0201110100000000")]),
        ("enwo", [(0, "0201110100000000"), (50, "0301030000000000")]),
        ("enwo", [(0, "0201410458020000")]),
    ],
)
def test_an_unfinished_gesture_cannot_pass(app, frames) -> None:
    with pytest.raises(ValueError, match="without its STOP|incomplete"):
        _bed(app, "314" if app == "enwo" else "2", *frames).respond("before", "-", b"", 1000, _no_reply)


def test_only_routes_of_the_four_apps_get_a_receiver() -> None:
    layout = {"services": {SERVICE: [TX, RX]}, "properties": {TX: ["write"], RX: ["notify"]}}
    assert build(Route("rmt_relax", "2", "any label", layout, {})) is not None
    for route in (
        Route("rmt_relax", "999", "any label", layout, {}),
        Route("rmt_relax", None, "any label", layout, {}),
        Route("easyctrl", "2", "any label", layout, {}),
        Route("gerbrsi", "2", "any label", {"services": {SERVICE: [RX]}}, {}),
        Route("gerbrsi", "2", "any label", {**layout, "properties": {TX: ["read"]}}, {}),
    ):
        assert build(route) is None


def _literals(app: str) -> set[str]:
    # Enwo's rows also list the frames that follow the release.
    rows = [frames for row in REPORTS[app]["vectors"] for frames in (row[2], *row[5:6])]
    return {frame[2:] for row in rows for frame in (row if isinstance(row, list) else [row])}


@pytest.mark.parametrize("instant", [0, 1])
def test_every_layout_is_full_and_sends_only_report_frames(instant: int) -> None:
    snapshot = wire_store.load(family=FAMILY)
    sent: dict[str, set[str]] = defaultdict(set)
    clocks = 0
    for sid, case in snapshot["scenarios"].items():
        wire_store.require_full(case)
        info = case["info"]
        app, number = sid.partition(":")[0], info["setup"]["protocol_variant"]
        row = REPORTS[app]["models"][number]
        timeline = wire_contract.timeline(case, snapshot["chars"], instant)
        subscriptions = [op for op in timeline.operations if isinstance(op.kind, str)]
        assert {op.characteristic for op in subscriptions} == ({RX} if app != "gerbrsi" else set())
        for op in timeline.operations:
            if not isinstance(op.kind, str):
                assert op.characteristic == TX and len(op.payload) == 8
                sent[app].add(op.payload[1:].hex())
        assert info["time_controls"] == (["alarm"] if row.get("clocks") else [])
        clocks += bool(row.get("clocks"))
    assert clocks == 17 + 13
    # Values a user picks differ from the reports' examples; the commands do not.
    for app, frames in sent.items():
        known = {frame[:6] for frame in _literals(app)}
        if app == "gerbrsi":
            known |= {"012002", "012202", "012302", "012402"}
        assert {frame[:6] for frame in frames} <= known
        # Curtain and airer buttons, and the sleep band's queries, are not bed controls.
        missing = known - {frame[:6] for frame in frames}
        assert missing == {
            "rmt_relax": set(),
            "cheers_relax": {"060000", "070000", "030211", "030311"},
            "gerbrsi": {"010971", "010171", "010571"},
            # The sleep module's ID serves the app's cloud report.
            "enwo": {"040bf0"},
        }[app]


@pytest.mark.parametrize(
    ("sid", "press", "stops"),
    [
        ("rmt_relax", "01020100000000", [(2120, "01000100000000")]),
        ("cheers_relax", "01020100000000", [(at, "01010000000000") for at in (2000, 2020, 2040)]),
        ("gerbrsi:103", "01020100000000", [(at, "01000100000000") for at in (2000, 2020, 2040)]),
        ("gerbrsi:1076", "01110100000000", [(at, "01010000000000") for at in (2000, 2020, 2040)]),
        ("enwo:314", "01110100000000", [(at, "01010000000000") for at in (2000, 2020, 2040)]),
    ],
)
def test_a_renewed_hold_ends_with_its_apps_release(sid, press, stops) -> None:
    snapshot = wire_store.load(family=FAMILY)
    case = snapshot["scenarios"][sid]
    timeline = wire_contract.timeline(case, snapshot["chars"], 0)
    writes = [op for op in timeline.operations if op.command == "lease:expire"]
    start = writes[0].at_ms
    presses = [op for op in writes if op.payload[1:].hex() == press]
    assert [op.at_ms - start for op in presses] == (
        list(range(0, 2000, 100)) if sid == "cheers_relax" else [0]
    )
    assert [
        (op.at_ms - start, op.payload[1:].hex()) for op in writes[len(presses) :]
    ] == stops


@pytest.mark.parametrize(
    "sid", ["rmt_relax", "cheers_relax", "gerbrsi:103", "gerbrsi:1076", "enwo:314"]
)
def test_a_lost_link_keeps_the_serial_and_gets_no_late_stop(sid) -> None:
    snapshot = wire_store.load(family=FAMILY)
    case = snapshot["scenarios"][sid]
    # A repeated press notices the loss itself, a single one when it releases.
    error = "ConnectionError" if sid == "cheers_relax" else "BedNotConnectedError"
    assert case["commands"]["fault:link_loss"].get("error") == error
    timeline = wire_contract.timeline(case, snapshot["chars"], 0)
    lost = [op for op in timeline.operations if op.command == "fault:link_loss"]
    flat, *keeps = [op for op in timeline.operations if op.command == "after_reconnect:flat"]
    assert [op.payload[1:4].hex() for op in keeps] == ["010300"] * (3 if sid == "enwo:314" else 0)
    assert {op.payload[1:].hex() for op in lost} == {"01010100000000"}
    # A CHEERS Z tap reuses the serial its last held press counted to.
    assert flat.payload[0] == lost[-1].payload[0] + (sid != "cheers_relax")


async def test_replay_rejects_a_changed_password_reply() -> None:
    snapshot = wire_store.load(family=FAMILY)
    sid = "rmt_relax:16"
    assert await wire_snapshot.replay(snapshot, [sid], require_full=True) == {}
    replies = snapshot["scenarios"][sid]["info"]["device"]
    assert [reply[4][2:8] for reply in replies] == ["8103f0", "8104f0", "8103f0", "8103f0"]
    replies[0][4] = replies[0][4].replace("8103f0", "8104f0")
    assert sid in await wire_snapshot.replay(snapshot, [sid], require_full=True)
