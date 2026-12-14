"""Intellibed Sleep Genius 2.1.67 reached vectors, E09 fields and Dec 5 follow-up."""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.intellibed import Intellibed, build

OLD = "intellibed"
HHC = "intellibed:hhc"
MISSING = "intellibed:remote_required"
FFE9 = "0000ffe9-0000-1000-8000-00805f9b34fb"
FFE4 = "0000ffe4-0000-1000-8000-00805f9b34fb"
FFE1 = "0000ffe1-0000-1000-8000-00805f9b34fb"
FAULT = "fault:link_loss"
RECONNECT = "reconnect:fault:link_loss"
VECTORS = {
    row["id"]: bytes.fromhex(row["expected_bytes"])
    for row in json.loads((Path(__file__).parent / "fixtures/intellibed/vectors.json").read_text())
}
ROUTES = [(OLD, "old", "P1", FFE9, FFE4), (HHC, "hhc", "P2", FFE1, FFE1)]


class _Trace:
    def __init__(self, sid: str, instant: int) -> None:
        snapshot = wire_store.load(family="intellibed")
        case = snapshot["scenarios"][sid]
        wire_store.require_full(case)
        info = case["info"]
        assert info["receiver"] == "model" and info["time_controls"] == []
        self.rows = {**case["commands"], **(info["second"]["commands"] if instant else {})}
        self.stream = wire_contract.timeline(case, snapshot["chars"], instant)
        self.writes: dict[str, list[tuple[int, bytes]]] = defaultdict(list)
        for op in self.stream.operations:
            if op.kind is True:
                start = self.rows[op.command].get("at_ms", 0)  # Background uses absolute time.
                self.writes[op.command].append((op.at_ms - start, op.payload))

    def assert_sent_state(
        self, command: str, key: str, value: object, *, consumed: int = 0
    ) -> None:
        """The last write of this HHC action publishes after delivery."""
        at = self.rows[command]["at_ms"] + self.writes[command][-1][0] + 7
        expected = [at, consumed, "state", key, value]
        assert any(wire_contract.same_json(row, expected) for row in self.stream.published)


def test_missing_remote_is_rejected_even_with_a_usable_hhc_layout() -> None:
    data = wire_store.load(family="intellibed")
    case = data["scenarios"][MISSING]
    assert wire_contract.verified_selection_refusal(case)
    assert (
        case["info"]["build_error"]
        == "ValueError: Choose the Intellibed OLD or HHC remote explicitly"
    )
    for key in ("gatt", "entry_data"):
        assert case["info"]["setup"][key] == data["scenarios"][HHC]["info"]["setup"][key]
    for instant in (0, 1):
        assert wire_contract.timeline(case, data["chars"], instant) == ([], [], [])


@pytest.mark.parametrize(("sid", "variant", "protocol", "tx", "rx"), ROUTES)
def test_selected_remote_identify_and_rejected_frames(
    sid: str,
    variant: str,
    protocol: str,
    tx: str,
    rx: str,
) -> None:
    scenario, layout = wire_inputs.case(sid)
    entry = scenario.entry_data
    assert ("base-i4" if sid == OLD else "hhc") in entry["ble_device_name"].lower()
    recipe = build(Route("intellibed", variant, MISSING, layout, entry))
    assert recipe and isinstance(recipe.bed, Intellibed)
    bed, notify = recipe.bed, Mock()
    assert build(Route("intellibed", None, sid, layout, entry)) is None
    layout["properties"][tx].remove("write")
    layout["properties"][tx].append("write-without-response")
    assert build(Route("intellibed", variant, sid, layout, entry)) is None

    # Identify sends one head-up packet. The idle threshold is synthetic.
    head_up = VECTORS[protocol + "-j"]
    bed.respond("write", tx, head_up, 7, notify)
    assert bed.active_movement(206) == "head up"
    assert bed.active_movement(207) is None
    notify.assert_not_called()
    bed.respond("before", "-", b"", 300, notify)
    bed.respond("subscribe", rx, b"", 300, notify)
    bed.respond("write", tx, head_up, 307, notify)
    with pytest.raises(ValueError, match="100 ms"):
        bed.respond("write", tx, head_up, 357, notify)
    bed.respond("write", tx, head_up, 407, notify)
    # The Dec 5 addendum proves both anti-snore builders unreachable.
    with pytest.raises(ValueError, match="unknown Intellibed .* command"):
        bed.respond("write", tx, VECTORS[protocol + "-b"], 507, notify)
    broken = bytearray(head_up)
    broken[3] ^= 1
    with pytest.raises(ValueError, match="invalid Intellibed .* frame"):
        bed.respond("write", tx, bytes(broken), 507, notify)
    with pytest.raises(ValueError, match="unexpected Intellibed GATT"):
        bed.respond("read", rx, b"", 507, notify)


def test_hhc_raw_timer_and_color_order() -> None:
    bed, notify = Intellibed("hhc"), Mock()
    bed.respond("subscribe", FFE1, b"", 0, notify)
    bed.respond("write", FFE1, bytes.fromhex("00020000"), 7, notify)
    assert bed.timer == 3 and bed.active_movement(7) is None
    bed.respond("write", FFE1, bytes.fromhex("24230002000002410d"), 14, notify)
    assert bed.timer == 3 and bed.active_movement(14) == "head up"
    bed.respond("write", FFE1, bytes.fromhex("242380f1000071410d"), 307, notify)
    bed.respond("write", FFE1, bytes.fromhex("242380e800026a410d"), 407, notify)
    with pytest.raises(ValueError, match="color sequence"):
        bed.respond("write", FFE1, VECTORS["P2-c()"], 507, notify)
    with pytest.raises(ValueError, match="unknown Intellibed HHC color"):
        bed.respond("write", FFE1, VECTORS["P2-w()"], 507, notify)
    bed.respond("write", FFE1, bytes.fromhex("242380e900523b410d"), 507, notify)
    bed.respond("write", FFE1, bytes.fromhex("242380ea00771d410d"), 607, notify)
    assert bed.color == (2, 82, 119)
    notify.assert_not_called()


def test_only_exact_rejections_are_explained() -> None:
    old, hhc = Intellibed("old"), Intellibed("hhc")
    error = "ServiceValidationError"
    detail = "The bed no longer offers this option. Reload the bed, then try again."
    assert old.intended("lights_on", error, detail, declared=False)
    assert hhc.intended("lights_on", error, detail, declared=False) is None
    assert old.intended("lights_on", error, detail, declared=True) is None
    assert old.intended("stop:back_close", error, detail, declared=True)
    assert old.intended("stop:back_close", error, detail + "!", declared=True) is None
    assert old.intended("stop:back_close", "ValueError", detail, declared=True) is None
    assert old.intended("stop:unknown", error, detail, declared=True) is None
    assert old.intended("stop_all", error, detail, declared=True) is None
    assert (
        old.intended(
            FAULT,
            "BedNotConnectedError",
            "The bed is not connected. Check that it is powered on and in range, then try again.",
            declared=True,
        )
        is None
    )


@pytest.mark.parametrize("instant", (0, 1))
@pytest.mark.parametrize(("sid", "variant", "protocol", "tx", "rx"), ROUTES)
def test_reached_commands_refresh_and_reconnect(
    instant: int,
    sid: str,
    variant: str,
    protocol: str,
    tx: str,
    rx: str,
) -> None:
    trace = _Trace(sid, instant)
    rows, writes, stream = trace.rows, trace.writes, trace.stream
    # All topology choices use just the selected link, with no side field.
    assert [
        (op.command, op.characteristic, op.kind) for op in stream.operations if op.kind is not True
    ] == [
        ("connect", rx, "notify"),
        (RECONNECT, rx, "notify"),
        ("session:unsubscribe", rx, "unnotify"),
    ]
    assert all(op.characteristic == tx for op in stream.operations if op.kind is True)
    vectors = {
        key.removeprefix(protocol + "-"): frame
        for key, frame in VECTORS.items()
        if key.startswith(protocol + "-") and key != protocol + "-b"
    }
    assert {frame for group in writes.values() for _, frame in group} == set(vectors.values())
    for key, code in {"flat": "f", "tv": "Q", "zero_g": "R", "lounge": "P"}.items():
        assert writes[f"preset_{key}"] == [(0, vectors[code])]
    for key, code in {
        "head_up": "C",
        "head_down": "B",
        "feet_up": "A",
        "feet_down": "z",
        "massage_off": "y",
        "timer_cycle": "D",
    }.items():
        assert writes[f"button:intellibed_{variant}_{key}"] == [(0, vectors[code])]

    unavailable = {"stop_all"}
    if sid == OLD:
        unavailable.update(("lights_on", "lights_off"))
        assert not writes["lights_on"] and not writes["lights_off"]
        assert writes["button:intellibed_old_light_toggle"] == [(100, vectors["q()"])]
        assert writes["light:after_reconnect"] == [(100, vectors["q()"])]
    assert not writes["stop_all"]
    for axis, alias, up, down in (("back", "head", "j", "i"), ("legs", "feet", "h", "g")):
        for direction, action, code in (("up", "open", up), ("down", "close", down)):
            expected = [(i * 100, vectors[code]) for i in range(10)]
            assert writes[f"{axis}_{direction}"] == writes[f"{alias}_{direction}"] == expected
            assert writes[f"cover:{axis}_{action}"] == expected
            probe = f"stop:{axis}_{action}"
            unavailable.add(probe)
            assert rows[probe]["call"]["stop_after_ms"] == 300
            assert writes[probe] == expected[:4]
        for stop in (f"{axis}_stop", f"{alias}_stop", f"cover:{axis}_stop"):
            assert rows[stop].get("ok", rows[stop]["status"]) == "no_writes" and not writes[stop]
    assert {k for k, row in rows.items() if "intended" in row} == unavailable | {FAULT}
    assert all(rows[k]["error"] == "ServiceValidationError" for k in unavailable)

    # OLD submits a tick at the expiry boundary. Neither route sends a release.
    for end, deadline, count in (("expire", 2000, 21 if sid == OLD else 20), ("stop", 1375, 14)):
        key = f"lease:{end}"
        row = rows[key]
        call = row["call"]
        assert (call["duration_ms"], call["renew_after_ms"]) == (1200, 800)
        assert call["move"]["action"] == "timed_move"
        if end == "stop":
            assert call["stop"] == {"entity": "cover", "key": "back", "action": "stop"}
        else:
            assert "stop" not in call
        assert (row["ended_ms"], row["before_release"]) == (deadline, count)
        assert writes[key] == [(i * 100, vectors["i"]) for i in range(count)]

    fault = rows[FAULT]
    assert writes[FAULT] == [(0, vectors["j"])]
    assert fault["error"] == "BedNotConnectedError" and fault["elapsed_ms"] == 100
    assert [row for row in stream.device if row[2] == "disconnect"] == [
        [fault["at_ms"] + 50, "before:" + FAULT, "disconnect", "-", "", "link_loss"]
    ]
    assert rows[RECONNECT]["at_ms"] == fault["at_ms"] + 100
    assert rows[RECONNECT]["handles"] == ([[258, tx], [260, rx]] if sid == OLD else [[258, tx]])
    assert not any(row[2] == "position" for row in stream.published)


@pytest.mark.parametrize("instant", (0, 1))
def test_old_changed_ffe4_status_is_diagnostic_only(instant: int) -> None:
    trace = _Trace(OLD, instant)
    stream = trace.stream
    expected = [
        ("connect", 1, 6, 1, 2),
        ("button:intellibed_old_head_up", 3, 6, 1, 2),
        ("button:intellibed_old_head_down", 1, 6, 1, 2),
        # Feet were already high when the increase arrived.
        ("button:intellibed_old_feet_down", 1, 3, 1, 2),
        ("button:intellibed_old_massage_off", 0, 0, 1, 255),
        ("button:intellibed_old_timer_cycle", 0, 0, 1, 1),
        ("button:intellibed_old_light_toggle", 0, 0, 0, 1),
        (RECONNECT, 0, 0, 0, 1),
        ("light:after_reconnect", 0, 0, 1, 1),
    ]
    reports = [(i, event) for i, event in enumerate(stream.device, 1) if event[2] == "notify"]
    diagnostics = []
    revision = 0
    for (i, event), (name, head, feet, light, timer) in zip(reports, expected, strict=True):
        op = stream.operations[event[1] - 1]
        assert op.command == name
        at = op.at_ms + (7 if op.kind is True else 0)
        raw = f"00000000000000{head:02x}{feet:02x}00000000{light:02x}{timer:02x}"
        fields = {"head": head, "feet": feet, "light": light, "timer": timer}
        sub = int(name in (RECONNECT, "light:after_reconnect"))
        assert event == [at, event[1], "notify", FFE4, raw, sub]
        revision = 1 if name == RECONNECT else revision + 1
        diagnostics.extend(
            [
                [at, i, "diagnostic", "raw_status", raw],
                [at, i, "diagnostic", "raw_fields", fields],
                [at, i, "diagnostic", "report_revision", revision],
            ]
        )
    at = trace.rows["session:unsubscribe"]["at_ms"]
    for key, value in (("raw_status", None), ("raw_fields", None), ("report_revision", 2)):
        diagnostics.append([at, len(stream.device), "diagnostic", key, value])
    assert [row for row in stream.published if row[2] == "diagnostic"] == diagnostics
    assert all(row[4] is None for row in stream.published if row[2] == "state")


@pytest.mark.parametrize("instant", (0, 1))
def test_hhc_commanded_state_colors_and_local_timer(instant: int) -> None:
    trace = _Trace(HHC, instant)
    rows, writes, stream = trace.rows, trace.writes, trace.stream
    assert [event[2] for event in stream.device] == ["disconnect"]
    assert writes["button:intellibed_hhc_timer_cycle"] == [(0, bytes.fromhex("00020000"))]
    for key, code, state in (("lights_on", "l", True), ("lights_off", "k", False)):
        assert writes[key] == [(100, VECTORS[f"P2-{code}()"])]
        trace.assert_sent_state(key, "under_bed_lights_on", state)
    # Report builder IDs in off, low, medium, high order.
    for zone, codes in (("head", "LJKI"), ("foot", "HFGE")):
        for level, code in enumerate(codes):
            key = (
                f"number:intellibed_hhc_massage_{zone}_intensity={level}"
                if level in (0, 3)
                else f"massage:{zone}_level_{level}"
            )
            assert writes[key] == [(100, VECTORS[f"P2-{code}()"])]
            trace.assert_sent_state(key, f"massage_{zone}_intensity", level)

    # Two component literals are shared across colors. Check each in its own sequence.
    for color, codes in {
        "blue": "ledc",
        "green": "lxwv",
        "light_blue": "luts",
        "purple": "lONM",
    }.items():
        key = f"select:intellibed_hhc_light_color={color}"
        assert writes[key] == [
            (300 + i * 100, VECTORS[f"P2-{code}()"]) for i, code in enumerate(codes)
        ]
        trace.assert_sent_state(key, "intellibed_light_color", color)
    assert writes["color:after_reconnect"] == writes["select:intellibed_hhc_light_color=blue"]
    trace.assert_sent_state("color:after_reconnect", "intellibed_light_color", "blue", consumed=1)

    for minutes, code in ((10, "m"), (20, "o"), (30, "n")):
        key = f"massage_timer_{minutes}"
        assert writes[key] == [(100, VECTORS[f"P2-{code}()"])]
        trace.assert_sent_state(key, "massage_timer", minutes)
    assert writes["massage:expire"] == writes["massage:before_loss"] == writes["massage_timer_10"]
    # Only the first timer expires. Disconnect cancels the second before the link is replaced.
    at = rows["massage:expire"]["at_ms"] + 107 + 600_000 + 100
    assert writes["background"] == [(at, VECTORS["P2-L()"]), (at + 7, VECTORS["P2-H()"])]
    assert [at + 7, 0, "state", "massage_head_intensity", 0] in stream.published
    assert [at + 14, 0, "state", "massage_foot_intensity", 0] in stream.published
    assert [at + 14, 0, "state", "massage_timer", None] in stream.published
    trace.assert_sent_state("massage:before_loss", "massage_timer", 10)
    assert [stream.device[0][0], 1, "state", "massage_timer", None] in stream.published
    assert rows["session:unsubscribe"]["at_ms"] > rows["massage:before_loss"]["at_ms"] + 600_207


async def test_replay_rejects_stale_but_valid_ffe4_state() -> None:
    data = wire_store.load(family="intellibed")
    assert await wire_snapshot.replay(data, [OLD], require_full=True) == {}
    case = data["scenarios"][OLD]
    stream = wire_contract.timeline(case, data["chars"], 0)
    events = case["info"]["device"]
    [event] = [
        e
        for e in events
        if e[2] == "notify"
        and stream.operations[e[1] - 1].command == "button:intellibed_old_head_up"
    ]
    assert events[0][4] == "000000000000000106000000000102"
    assert event[4] == "000000000000000306000000000102"
    event[4] = events[0][4]
    failures = await wire_snapshot.replay(data, [OLD], require_full=True)
    assert failures[OLD].startswith("published at ") and "raw_status" in failures[OLD]


async def test_hhc_replay_detects_a_different_color_after_reconnect() -> None:
    data = wire_store.load(family="intellibed")
    assert await wire_snapshot.replay(data, [HHC], require_full=True) == {}
    call = data["scenarios"][HHC]["commands"]["color:after_reconnect"]["call"]
    assert call["value"] == "blue"
    call["value"] = "green"
    failures = await wire_snapshot.replay(data, [HHC], require_full=True)
    # Both start with light-on. The first color component must differ.
    assert failures[HHC].startswith("command color:after_reconnect write 1:")
