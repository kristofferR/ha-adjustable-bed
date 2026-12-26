"""ComfortCareBed product 86, using the frozen P1 and P2 action vectors."""

from __future__ import annotations

import asyncio
import json
from collections import defaultdict
from pathlib import Path

import pytest

from scripts import wire_contract, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.comfort_bed import ComfortBed, build

_N1 = "comfort_bed"
_W1 = "comfort_bed:w1"
_RIGHT = "comfort_bed:w1:right"
_TX = "d44bc439-abfd-45a2-b575-925416129600"
_RX = "d44bc439-abfd-45a2-b575-925416129601"
_SERVICE = "0000fee9-0000-1000-8000-00805f9b34fb"
_VECTORS = {
    row["id"]: bytes.fromhex(row["expected_bytes"])
    for row in json.loads(
        (Path(__file__).parent / "fixtures/comfort_bed/vectors.json").read_bytes()
    )
}
_MOVES = {
    "head_up": ("back_open", "24"),
    "head_down": ("back_close", "25"),
    "feet_up": ("legs_open", "26"),
    "feet_down": ("legs_close", "27"),
    "cover:head_feet_open": ("head_feet_open", "29"),
    "cover:head_feet_close": ("head_feet_close", "2a"),
}
_TAPS = {
    "lights_toggle": "3c",
    "preset_flat": "reset",
    "button:comfort_bed_sync": "sync",
    "preset_tv": "tv-recall",
    "button:comfort_bed_save_tv": "tv-save",
    "preset_anti_snore": "snore-recall",
    "button:comfort_bed_save_anti_snore": "snore-save",
    "preset_zero_g": "zero-recall",
    "button:comfort_bed_save_zero_g": "zero-save",
    "button:comfort_bed_save_lounge": "lounge-save",
    "memory_recall_1": "memory1-recall",
    "memory_program_1": "memory1-save",
    "memory_recall_2": "memory2-recall",
    "memory_program_2": "memory2-save",
    "button:comfort_bed_massage_head_up": "massage-head",
    "button:comfort_bed_massage_foot_up": "massage-foot",
    "button:comfort_bed_massage_mode": "massage-mode",
    "button:comfort_bed_massage_off": "massage-off",
    "massage_timer_10": "massage-10",
    "massage_timer_20": "massage-20",
    "massage_timer_30": "massage-30",
}


@pytest.mark.parametrize("sid", (_N1, _W1, _RIGHT))
@pytest.mark.parametrize("instant", (0, 1))
def test_product_86_exchange(sid: str, instant: int) -> None:
    snapshot = wire_store.load(family=_N1)
    case = snapshot["scenarios"][sid]
    wire_store.require_full(case)
    info = case["info"]
    assert info["time_controls"] == []
    commands = dict(
        wire_contract.ordered(case["commands"], info["second"]["commands"] if instant else {})
    )
    ops, device, published = wire_contract.timeline(case, snapshot["chars"], instant)
    tx, rx = (
        ("6e400002-b5a3-f393-e0a9-e50e24dcca9e", "6e400003-b5a3-f393-e0a9-e50e24dcca9e")
        if sid == _N1
        else (_TX, _RX)
    )
    protocol = "P1" if sid == _N1 else "P2"
    side = int(sid == _RIGHT)

    def vector(key: str, selected: int = side) -> bytes:
        return _VECTORS[f"{protocol}-{key}-{selected}"]

    writes: dict[str, list[tuple[int, bytes]]] = defaultdict(list)
    for op in ops:
        if op.kind == "notify":
            assert op.command in ("connect", "reconnect:fault:link_loss")
            assert op.characteristic == rx
            continue
        assert op.kind is (sid == _RIGHT) and op.characteristic == tx
        writes[op.command].append((op.at_ms - commands[op.command]["at_ms"], op.payload))
    startup = [
        (100, _VECTORS[f"{protocol}-exitlimit"]),
        (1107, _VECTORS[f"{protocol}-query-clock"]),
        (1207, _VECTORS[f"{protocol}-query-light"]),
    ]
    assert writes["connect"] == startup
    assert ops[0].kind == "notify" and ops[0].at_ms == 0
    capabilities = [event for event in device if event[4] in ("6e09010078", "6e0e00037f")]
    assert capabilities[:2] == [
        [1114, 3, "notify", rx, "6e09010078", 0],
        [1214, 4, "notify", rx, "6e0e00037f", 0],
    ]
    assert len(device) == (7 if sid == _RIGHT else 2)
    assert len(capabilities) == (4 if sid == _RIGHT else 2)
    for index, event in enumerate(device, 1):
        when, trigger, kind, _, payload, _ = event
        if kind == "disconnect":
            continue
        query = ops[trigger - 1]
        if query.kind == "notify":
            assert sid == _RIGHT and payload == "6e20090601020001a1"
            assert when == query.at_ms
            assert [
                when,
                index,
                "diagnostic",
                "comfort_bed_reported_settings",
                {"anti_snore_enabled": True},
            ] in published
            assert [when, index, "diagnostic", "comfort_bed_capability_replies", {}] in published
            continue
        assert payload in ("6e09010078", "6e0e00037f")
        assert when == query.at_ms + 7
        clock = payload == "6e09010078"
        assert query.payload == startup[1 if clock else 2][1]
        value = {"clock_feature": True} if clock else {"clock_feature": True, "light_feature": True}
        assert [when, index, "diagnostic", "comfort_bed_capability_replies", value] in published
    fields = {"comfort_bed_side", "massage_timer", "comfort_bed_capability_replies"}
    if sid == _RIGHT:
        fields.add("comfort_bed_reported_settings")
    assert {row[3] for row in published} == fields
    assert [row[4] for row in published if row[3] == "massage_timer" and row[4] is not None] == [
        10,
        20,
        30,
    ]

    stop = vector("6e")
    for command, (gesture, code) in _MOVES.items():
        assert writes[command] == [
            *((t, vector(code)) for t in range(100, 1100, 100)),
            (1100, stop),
        ]
        assert writes[f"stop:{gesture}"] == [(100, vector(code)), (200, vector(code)), (300, stop)]
    assert writes["stop_all"] == [(93, stop)]
    for name, key in _TAPS.items():
        # The app lets go of the head and foot massage keys, and of no other.
        release = [(193, stop)] if key in ("massage-head", "massage-foot") else []
        assert writes[name] == [(93, vector(key)), *release]
    # The plan selects right before Lounge. The Nordic byte has no side field.
    assert writes["preset_lounge"] == [(93, vector("lounge-recall", int(sid != _N1)))]
    if sid == _W1:
        assert writes["left:lounge"] == [(93, vector("lounge-recall"))]
    for name in ("reset", "sync", "timer_10", "timer_20", "timer_30"):
        short_hold = commands[f"hold_{name}"]
        assert short_hold["call"]["args"] == [name, 1000]
        assert short_hold["status"] == "no_writes"
        long_key = name.replace("timer_", "massage-") + "-hold"
        assert writes[f"long:{name}"] == [(3000, vector(long_key))]
    for end, deadline, release in (("expire", 2000, 2000), ("stop", 1375, 1400)):
        name = f"lease:{end}"
        row = commands[name]
        call = row["call"]
        assert (call["mode"], call["duration_ms"], call["renew_after_ms"]) == ("stream", 1200, 800)
        assert row["ended_ms"] == call["end_after_ms"] == deadline
        # The plan started a position on each side of this bed. The held key ended the left
        # one, so Stop ends the right one and lets both keys go.
        ends = [
            (1500, vector("24", 1)), (1600, vector("24", 1)), (1707, vector("6e", 1)),
            (1807, vector("6e", 0)),
        ] if (sid, end) == (_W1, "stop") else []
        assert writes[name] == [
            *((t, vector("25")) for t in range(100, release, 100)),
            (release, stop),
            *ends,
        ]
        assert row["before_release"] == len(writes[name]) - len(ends) - 1

    assert {k for k, row in commands.items() if row.get("intended")} == (
        {"fault:link_loss"} if sid == _RIGHT else set()
    )
    if sid == _RIGHT:
        fault = commands["fault:link_loss"]
        assert writes["fault:link_loss"] == [(100, vector("24")), (200, vector("24"))]
        assert (fault["error"], fault["elapsed_ms"]) == ("BedNotConnectedError", 300)
        assert device[3] == [
            fault["at_ms"] + 250,
            "before:fault:link_loss",
            "disconnect",
            "-",
            "",
            "link_loss",
        ]
        reconnect = commands["reconnect:fault:link_loss"]
        assert reconnect["handles"] == [[258, tx], [259, rx]]
        assert writes["reconnect:fault:link_loss"] == startup
        assert [reconnect["at_ms"], 4, "state", "comfort_bed_side", "right"] in published
        assert writes["after_reconnect:head_down"] == writes["head_down"]


def test_w1_latch_and_capability_order() -> None:
    bed = ComfortBed(_TX, _RX, raw=False, drop_motion=True)
    replies: list[bytes] = []

    def respond(action: str, data: str = "", target: str = _TX) -> None:
        bed.respond(action, target, bytes.fromhex(data), 0, lambda _, frame: replies.append(frame))

    respond("subscribe", target=_RX)
    with pytest.raises(ValueError, match="startup"):
        respond("write", "6e08010178")
    for frame in ("6e02010071", "6e08010178", "6e0a000179"):
        respond("write", frame)
    assert replies == [bytes.fromhex("6e09010078"), bytes.fromhex("6e0e00037f")]
    for invalid in ("6e01022495", "6e01012493", "24", "6e02012495"):
        with pytest.raises(ValueError):
            respond("write", invalid)
    respond("write", "6e01012494")
    for invalid in ("6e01006edd", "6e01012595", "6e01010070"):
        with pytest.raises(ValueError, match="before STOP"):
            respond("write", invalid)
    with pytest.raises(ValueError, match="missing"):
        respond("before")
    respond("write", "6e01016ede")
    respond("before")
    respond("write", "6e01010070")
    respond("before")
    assert len(replies) == 2

    error = "BedNotConnectedError"
    detail = "The bed is not connected. Check that it is powered on and in range, then try again."
    assert bed.intended("fault:link_loss", error, detail, declared=True) is None
    respond("write", "6e01012494")
    respond("disconnect")
    assert bed.intended("fault:link_loss", error, detail, declared=True)
    assert bed.intended("fault:link_loss", error, "different failure", declared=True) is None
    assert bed.intended("head_up", error, detail, declared=True) is None


def test_w1_property_overrides_and_service_boundary() -> None:
    props = {"*": ["write"], _RX: ["notify"]}
    layout = {"services": {_SERVICE: [_TX, _RX]}, "properties": props}
    route = Route(_N1, None, _W1, layout, {})
    assert build(route) is not None
    props[_TX] = []
    assert build(route) is None
    props[_TX] = ["write-without-response"]
    assert build(route) is None
    props[_TX] = ["write"]
    layout["services"] = {_SERVICE: [_TX], "other": [_RX]}
    assert build(route) is None


def test_replay_detects_an_earlier_valid_capability_reply() -> None:
    snapshot = wire_store.load(family=_N1)
    device = snapshot["scenarios"][_N1]["info"]["device"]
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire_snapshot.replay(snapshot, [_N1], require_full=True)) == {}
        device[1][4] = device[0][4]
        failures = runner.run(wire_snapshot.replay(snapshot, [_N1], require_full=True))
        assert "published" in failures[_N1]
