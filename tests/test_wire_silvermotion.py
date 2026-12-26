"""SILVERmotion custom-LDP exchanges, against the independent native vectors."""

from __future__ import annotations

import asyncio
from collections import defaultdict

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.silvermotion import build
from tests.silvermotion_vectors import VECTORS

FAMILY = "silvermotion"
SILENT = "silvermotion:no_ack"
CHAR = "b9934c44-5c91-462b-80a1-30fccc29d758"
ACK = ("c0040132f1738b", "377bb36555a1c0")
CHUNKS = {name: chunks for name, *_, chunks in VECTORS}
BY_WIRE = {chunks: name for name, chunks in CHUNKS.items()}
type Frames = dict[str, list[tuple[int, str]]]


def _run(sid: str, instant: int) -> tuple[dict, wire_contract.Timeline, Frames]:
    snapshot = wire_store.load(family=FAMILY)
    case = snapshot["scenarios"][sid]
    wire_store.require_full(case)
    assert case["info"]["time_controls"] == []
    rows = dict(
        wire_contract.ordered(
            case["commands"], case["info"]["second"]["commands"] if instant else {}
        )
    )
    trace = wire_contract.timeline(case, snapshot["chars"], instant)
    frames: Frames = defaultdict(list)
    ops = iter(enumerate(trace.operations, 1))
    subscriber = -1
    events = []
    for _, op in ops:
        name = op.command
        assert op.characteristic == CHAR
        if op.kind == "notify":
            subscriber += 1
            assert name == ("connect", "reconnect:fault:link_loss")[subscriber]
            assert op.at_ms == rows[name]["at_ms"] and not op.payload
            continue
        assert op.kind is False and len(op.payload) == 20
        if name == "fault:link_loss":
            assert op.payload.hex() == CHUNKS["back_up"][0]
            events.append(
                [op.at_ms + 12, "before:fault:link_loss", "disconnect", "-", "", "link_loss"]
            )
            continue
        trigger, tail = next(ops)
        assert tail.kind is False and (tail.command, tail.characteristic) == (name, CHAR)
        assert tail.at_ms == op.at_ms + 17  # 7 ms transport and the 10 ms native send gap.
        key = BY_WIRE[(op.payload.hex(), tail.payload.hex())]
        frames[name].append((op.at_ms - rows[name].get("at_ms", 0), key))
        if sid != SILENT:
            events.extend(
                [tail.at_ms + 7, trigger, "notify", CHAR, data, subscriber] for data in ACK
            )
    assert subscriber == (0 if sid == SILENT else 1)
    assert trace.device == events
    assert {key for records in frames.values() for _, key in records} == CHUNKS.keys()
    return rows, trace, frames


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("sid", [FAMILY, SILENT])
def test_native_frames_and_response_pacing(sid: str, instant: int) -> None:
    rows, trace, frames = _run(sid, instant)
    assert trace.operations[0] == (0, "connect", CHAR, "notify", b"")
    assert trace.operations[1].command == "head_stop"
    assert frames["head_stop"] == frames["stop_all"] == [(0, "release")]
    frame_ms = 1034 if sid == SILENT else 34
    assert rows["back_up"]["at_ms"] == frame_ms
    for name, key in [
        ("preset_flat", "flat"),
        ("memory_recall_1", "memory_1"),
        ("memory_recall_2", "memory_2"),
    ]:
        assert frames[name] == [(0, "any_key"), (frame_ms + 50, key)]
    if sid != SILENT:
        assert frames["stop_after_flat"] == [
            (0, "any_key"), (84, "flat"), (118, "back_up"), (302, "release"),
        ]
    for name, key in {
        "memory_program_1": "save_memory_1",
        "memory_program_2": "save_memory_2",
        "preset_anti_snore": "anti_snore",
        "preset_zero_g": "zero_g",
        "preset_lounge": "lounge",
        "lights_toggle": "light_toggle",
        "lights_off": "light_off",
        "massage_intensity_up": "massage_up",
        "massage_intensity_down": "massage_down",
        "massage_off": "massage_off",
    }.items():
        assert frames[name] == [(0, key)]
    # Form Two is wire id 2 and Form Three is id 1, opposite the analytics numbering.
    for key in (
        "massage_form_one",
        "massage_form_two",
        "massage_form_three",
        "leg_up",
        "breakfast",
        "flat_reset",
        "factory_reset",
        "light_off",
    ):
        assert frames[f"button:{key}"] == [(0, key)]
    for axis in ("back", "legs"):
        for direction, action in (("up", "open"), ("down", "close")):
            key = f"{axis}_{direction}"
            cover = f"{axis}_{action}"
            assert {command for _, command in frames[key][:-1]} == {key}
            assert frames[key][-1][1] == "release"
            if sid == SILENT:
                assert frames[f"cover:{cover}"] == [(0, key), (1034, key), (2068, "release")]
                assert frames[f"hold_{key}"] == [(0, key), (1034, "release")]
                assert frames[f"stop:{cover}"] == [(0, key), (300, "release"), (1334, "release")]
            else:
                assert frames[f"cover:{cover}"] == [
                    *((t, key) for t in range(0, 1500, 150)),
                    (1500, "release"),
                ]
                assert frames[f"hold_{key}"] == [
                    *((t, key) for t in range(0, 1000, 150)),
                    (1000, "release"),
                ]
                assert frames[f"stop:{cover}"] == [
                    (0, key),
                    (150, key),
                    (300, key),
                    (334, "release"),
                    (368, "release"),
                ]


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("sid", [FAMILY, SILENT])
def test_renewal_and_stop_between_fragments(sid: str, instant: int) -> None:
    rows, _, frames = _run(sid, instant)
    for label in ("lease:expire", "lease:stop"):
        row = rows[label]
        call = row["call"]
        assert (call["mode"], call["duration_ms"], call["renew_after_ms"], call["ceiling_ms"]) == (
            "stream",
            1200,
            800,
            30000,
        )
        assert call["move"]["args"] == ["back_up", 30000]
        if label == "lease:expire":
            assert row["ended_ms"] == 2000
            assert row["before_release"] == (4 if sid == SILENT else 28)
            starts = (0, 1034) if sid == SILENT else range(0, 2000, 150)
            assert frames[label] == [*((t, "back_up") for t in starts), (2000, "release")]
        elif sid == SILENT:
            assert (row["ended_ms"], row["before_release"]) == (1375, 4)
            assert frames[label] == [
                (0, "back_up"),
                (1034, "back_up"),
                (1375, "release"),
                (2409, "release"),
            ]
        else:
            # STOP at 1362 lies between the prefix at 1350 and its tail at 1367.
            assert (row["ended_ms"], row["before_release"]) == (1362, 19)
            assert frames[label] == [
                *((t, "back_up") for t in range(0, 1351, 150)),
                (1384, "release"),
                (1418, "release"),
            ]


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("sid", [FAMILY, SILENT])
def test_local_massage_timer_and_link_replacement(sid: str, instant: int) -> None:
    rows, trace, frames = _run(sid, instant)
    # No measurement or success state is inferred from the acknowledgement.
    assert all(event[2:4] == ["state", "massage_timer"] for event in trace.published)
    assert trace.published[0] == [0, 0, "state", "massage_timer", 0]
    for minutes in range(1, 41):
        key = f"massage_timer_{minutes}"
        assert rows[key]["status"] == "no_writes" and key not in frames
        event = trace.published[minutes]
        assert (event[0], event[-1]) == (rows[key]["at_ms"], minutes)
    if sid == SILENT:
        assert len(trace.published) == 41 and "background" not in rows
        return
    # The timer counts from when it was chosen. The massage key before it starts none.
    assert frames["timer:start"] == [(0, "massage_form_two")]
    chosen = rows["timer:one_minute"]["at_ms"]
    assert (trace.published[41][0], trace.published[41][-1]) == (chosen, 1)
    assert frames["background"] == [(chosen + 60000, "massage_off")]
    assert trace.published[42][-1] == 0
    assert frames["timer:after_expiry"] == [(0, "light_toggle")]
    lost = rows["fault:link_loss"]
    assert lost["error"] == "ConnectionError" and lost["intended"]
    assert lost["elapsed_ms"] == 17 and len(lost["writes"]) == 1
    reconnect = rows["reconnect:fault:link_loss"]
    assert reconnect["handles"] == [[258, CHAR]]
    assert reconnect["at_ms"] == lost["at_ms"] + 17
    assert trace.published[43:] == [
        [
            reconnect["at_ms"],
            next(i for i, row in enumerate(trace.device, 1) if row[2] == "disconnect"),
            "state",
            "massage_timer",
            0,
        ]
    ]
    assert frames["after_reconnect:back_up"] == frames["cover:back_open"]


def test_last_corrupt_ack_adds_a_silent_timeout_in_replay() -> None:
    snapshot = wire_store.load(family=FAMILY)
    info = snapshot["scenarios"][FAMILY]["info"]
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire_snapshot.replay(snapshot, [FAMILY], require_full=True)) == {}
        assert info["device"][-1][4] == ACK[1]
        info["device"][-1][4] = "367bb36555a1c0"
        errors = runner.run(wire_snapshot.replay(snapshot, [FAMILY], require_full=True))
        end = info["plan_end_ms"]
        assert errors[FAMILY] == f"plan_end_ms: {end + 1000} != {end}"


def test_partial_frame_is_bound_to_one_subscription() -> None:
    scenario, layout = wire_inputs.case(FAMILY)
    route = Route(FAMILY, None, "renamed", layout, scenario.entry_data)
    recipe = build(route)
    assert recipe
    bed = recipe.bed
    reports: list[tuple[str, str]] = []

    def notify(uuid: str, data: bytes) -> None:
        reports.append((uuid, data.hex()))

    start, tail = (bytes.fromhex(chunk) for chunk in CHUNKS["back_up"])
    with pytest.raises(ValueError, match="subscribed"):
        bed.respond("write", CHAR, start, 0, notify)
    bed.respond("subscribe", CHAR, b"", 0, notify)
    # The bare SimplicityFrame back-up literal uses the same UUID but a different envelope.
    with pytest.raises(ValueError, match="first chunk"):
        bed.respond("write", CHAR, bytes.fromhex("c00a85cbf95a9e86b85dc23ac0"), 7, notify)
    bed.respond("write", CHAR, start, 24, notify)
    with pytest.raises(ValueError, match="chunk delay"):
        bed.respond("write", CHAR, tail, 25, notify)
    with pytest.raises(ValueError, match="tail"):
        bed.respond("write", CHAR, bytes.fromhex(CHUNKS["legs_up"][1]), 41, notify)
    bed.respond("disconnect", "-", b"", 42, notify)
    detail = "SILVERmotion physical session or configuration changed"
    assert bed.intended("fault:link_loss", "ConnectionError", detail, declared=True)
    assert not bed.intended("fault:link_loss", "ConnectionError", detail, declared=False)
    assert not bed.intended("fault:link_loss", "ConnectionError", "other", declared=True)
    assert not bed.intended("after_reconnect:back_up", "ConnectionError", detail, declared=True)
    bed.respond("subscribe", CHAR, b"", 50, notify)
    with pytest.raises(ValueError, match="first chunk"):
        bed.respond("write", CHAR, tail, 57, notify)
    assert not reports
    bed.respond("write", CHAR, start, 74, notify)
    assert not reports
    bed.respond("write", CHAR, tail, 91, notify)
    assert reports == [(CHAR, data) for data in ACK]
    with pytest.raises(ValueError, match="unfinished"):
        bed.respond("before", "-", b"", 92, notify)
    first, last = CHUNKS["legs_down"]
    bed.respond("write", CHAR, bytes.fromhex(first), 108, notify)
    with pytest.raises(ValueError, match="without release"):
        bed.respond("write", CHAR, bytes.fromhex(last), 125, notify)
    assert len(reports) == 2
    layout["properties"][CHAR] = ["write-without-response"]
    assert build(route) is None


def test_silent_receiver_checks_recall_and_massage_gates() -> None:
    _, layout = wire_inputs.case(SILENT)
    recipe = build(
        Route(
            FAMILY,
            None,
            "other",
            layout,
            {"product_type": "king", "has_massage": False},
            {"silent": True},
        )
    )
    assert recipe
    bed = recipe.bed

    def quiet(uuid: str, data: bytes) -> None:
        pytest.fail(f"unexpected reply on {uuid}: {data.hex()}")

    def send(key: str, at_ms: int) -> None:
        first, tail = CHUNKS[key]
        bed.respond("write", CHAR, bytes.fromhex(first), at_ms + 7, quiet)
        bed.respond("write", CHAR, bytes.fromhex(tail), at_ms + 24, quiet)

    bed.respond("subscribe", CHAR, b"", 0, quiet)
    with pytest.raises(ValueError, match="massage disabled"):
        send("massage_form_one", 0)
    with pytest.raises(ValueError, match="missing SILVERmotion AnyKey"):
        send("memory_2", 34)
    send("any_key", 68)
    with pytest.raises(ValueError, match="AnyKey delay"):
        send("memory_2", 102)
    send("memory_2", 152)
    bed.respond("before", "-", b"", 180, quiet)
