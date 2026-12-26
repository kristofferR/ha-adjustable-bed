"""Each Ortho app's own published vectors, lifecycle, gestures and status channel."""

import json
from collections import defaultdict
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.ortho_falcon import Ortho, build

_FAMILY = "ortho_falcon"
_SCOPED = "ortho_titan_10:scoped_wwr"
_PATH = Path(__file__).parent / "fixtures/ortho_falcon"
_FILES = {
    "ortho_falcon": "vectors.json",
    "ortho_falcon_102": "vectors_102.json",
    "ortho_titan": "vectors_titan.json",
    "ortho_titan_10": "vectors_titan_10.json",
}
_CASES = [*_FILES, _SCOPED]
_TX_SERVICE = "0000ffe5-0000-1000-8000-00805f9b34fb"
_RX_SERVICE = "0000ffe0-0000-1000-8000-00805f9b34fb"
_TX = "0000ffe9-0000-1000-8000-00805f9b34fb"
_RX = "0000ffe4-0000-1000-8000-00805f9b34fb"
_CLEAR = "ed80030000000000000000000000008f"
_SET = ("ed80030304400900000000000000003f", "ed80030304100900000000000000006f")
_QUERY = "e180039b"
_ZERO = "e6fe16000000000005"
_DISCONNECTED = (
    "The bed is not connected. Check that it is powered on and in range, then try again."
)
_RECONNECT = "reconnect:fault:link_loss"


async def test_characteristics_on_the_wrong_services_do_not_unlock_control() -> None:
    scenario, _ = wire_inputs.case(_FAMILY)
    layout = {"services": {_TX_SERVICE: [_RX], _RX_SERVICE: [_TX]}}
    assert build(Route(_FAMILY, None, "any", layout, {})) is None
    case = await wire_snapshot.capture_scenario(scenario, layout, family=_FAMILY)
    row = case["commands"]["connect"]
    assert (row["error"], row["detail"], row["writes"]) == (
        "BedNotConnectedError",
        "This receiver does not expose the expected command and status channels.",
        [],
    )
    assert not case["commands"]["head_up"]["writes"]


@pytest.mark.parametrize("app", _FILES)
def test_layout_guards_and_release_sequences(app: str) -> None:
    _, layout = wire_inputs.case(app)
    route = Route(app, None, "any", layout, {})
    assert build(replace(route, variant="other")) is None
    assert build(replace(route, layout={**layout, "properties": {_TX: []}})) is None
    assert build(replace(route, layout={**layout, "properties": {"*": ["write"]}})) is None
    recipe = build(route)
    assert recipe and isinstance(recipe.bed, Ortho)
    bed, notify = recipe.bed, Mock()

    def write(frame: str, at: int = 0) -> None:
        bed.respond_gatt("write", _TX_SERVICE, _TX, bytes.fromhex(frame), at, notify)

    with pytest.raises(ValueError, match="subscription"):
        write(_QUERY)
    with pytest.raises(ValueError, match="wrong Ortho service"):
        bed.respond_gatt("subscribe", _TX_SERVICE, _RX, b"", 0, notify)
    bed.respond_gatt("subscribe", _RX_SERVICE, _RX, b"", 0, notify)
    with pytest.raises(ValueError, match="checksum"):
        write("e6fe16010000000005")
    with pytest.raises(ValueError, match="model zero"):
        write("e6fe16010000000103")
    modern = app in ("ortho_falcon_102", "ortho_titan")
    with pytest.raises(ValueError, match="layout"):
        write("e6fe16000004000001" if modern else "e6fe160040000000c5")
    if app.startswith("ortho_titan"):
        for falcon_only in ("e6fe164000000000c5", "e6fe160000400000c5"):
            with pytest.raises(ValueError, match="layout"):
                write(falcon_only)
    write("e6fe16010000000004")
    with pytest.raises(ValueError, match="motor release"):
        write(_QUERY)
    write(_ZERO)
    with pytest.raises(ValueError, match="incomplete"):
        bed.respond("before", "-", b"", 0, notify)
    with pytest.raises(ValueError, match="duplicate"):
        write("e6fe16010000000004")
    write(_ZERO)
    with pytest.raises(ValueError, match="clock"):
        write(_SET[0])
    write("e780017e00020304050b")
    with pytest.raises(ValueError, match="one-shot"):
        write(_SET[1])
    write(_SET[0])
    with pytest.raises(ValueError, match="raw STOP"):
        write(_QUERY)
    write(_ZERO)
    write(_CLEAR)
    with pytest.raises(ValueError, match="duplicate"):
        write(_ZERO)
    write(_CLEAR)
    write(_ZERO)
    notify.assert_not_called()
    assert not bed.intended("fault:link_loss", "BedNotConnectedError", _DISCONNECTED, declared=True)
    write("e6fe16040000000001", 7)
    write("e6fe16040000000001", 107)
    bed.respond("disconnect", "-", b"", 155, notify)
    assert bed.intended("fault:link_loss", "BedNotConnectedError", _DISCONNECTED, declared=True)
    assert not bed.intended(
        "fault:link_loss", "BedNotConnectedError", _DISCONNECTED, declared=False
    )
    assert not bed.intended("fault:link_loss", "BedNotConnectedError", "changed", declared=True)
    assert not bed.intended("feet_up", "BedNotConnectedError", _DISCONNECTED, declared=True)
    with pytest.raises(ValueError, match="subscription"):
        write(_QUERY)


@pytest.mark.parametrize("sid", _CASES)
@pytest.mark.parametrize("instant", [0, 1])
def test_app_specific_wire_controls(sid: str, instant: int) -> None:
    snapshot = wire_store.load(family=_FAMILY)
    case = snapshot["scenarios"][sid]
    info = {**case["info"], **(case["info"]["second"] if instant else {})}
    rows = dict(wire_contract.ordered(case["commands"], info.get("commands", {})))
    trace = wire_contract.timeline(case, snapshot["chars"], instant)
    app = info["bed_type"]
    falcon = app.startswith("ortho_falcon")
    assert info["receiver"] == "model" and info["time_controls"] == ["clock", "alarm"]
    assert not info.get("gaps") and not info.get("interrupted_writes")
    writes: dict[str, list[tuple[int, str]]] = defaultdict(list)
    for ordinal, op in enumerate(trace.operations, 1):
        if op.kind == "notify":
            assert op.characteristic == _RX
        else:
            assert op.characteristic == _TX and op.kind is (sid != _SCOPED)
        if sid == _SCOPED:
            assert info["gatt_services"][str(ordinal)] == (
                _RX_SERVICE if op.kind == "notify" else _TX_SERVICE
            )
        writes[op.command].append((op.at_ms - rows[op.command]["at_ms"], op.payload.hex()))
    assert writes.pop("connect") == writes.pop(_RECONNECT) == [(0, "")]
    assert min(handle for handle, _ in rows[_RECONNECT]["handles"]) == 258

    # The live control vectors lead each app's file, before its clock and alarm samples.
    vectors = json.loads((_PATH / _FILES[app]).read_text())
    frames = [bytes.fromhex(v["expected_bytes"]) for v in vectors[: 22 if falcon else 19]]
    keys = {int.from_bytes(frame[3:7], "little"): frame.hex() for frame in frames}
    assert len(keys) == len(frames) and keys[0] == _ZERO
    if falcon:
        # The app can build this wave frame, but no button on its screen sends it.
        del keys[0x400000]
    assert {op.payload.hex() for op in trace.operations if op.payload[:1] == b"\xe6"} == set(
        keys.values()
    )
    for name, up, down in [("head", 1, 2), ("feet", 4, 8), ("lumbar", 64, 128)]:
        if name == "lumbar" and not falcon:
            continue
        axis = {"head": "back", "feet": "legs", "lumbar": "lumbar"}[name]
        for prefix in {name, axis, f"cover:{axis}"}:
            assert writes.pop(f"{prefix}_stop") == [(0, _ZERO), (7, _ZERO)]
        for word, direction, action in ((up, "up", "open"), (down, "down", "close")):
            taps = [(i * 100, keys[word]) for i in range(10)]
            for command in {f"{name}_{direction}", f"{axis}_{direction}", f"cover:{axis}_{action}"}:
                assert writes.pop(command) == [*taps, (907, _ZERO), (914, _ZERO)]
            assert writes.pop(f"stop:{axis}_{action}") == taps[:3] + [
                (300 + 7 * i, _ZERO) for i in range(4)
            ]
    assert writes.pop("stop_all") == [(0, _ZERO), (7, _ZERO)]
    memory = (0x4000, 0x10000) if app in ("ortho_falcon_102", "ortho_titan") else (0x10000, 0x40000)
    for preset, word in (("zero_g", 0x1000), ("reading", 0x2000), ("anti_snore", 0x8000)):
        assert writes.pop(f"preset_{preset}") == [(0, keys[word])]
        assert writes.pop(f"hold_{preset}") == [(i * 100, keys[word]) for i in range(10)]
    for slot, word in enumerate(memory, 1):
        assert writes.pop(f"memory_recall_{slot}") == [(0, keys[word])]
        for action in ("hold", "recall"):
            assert writes.pop(f"{action}_memory_{slot}") == [
                (i * 100, keys[word]) for i in range(10)
            ]
    singles = {
        "preset_flat": 0x8000000,
        "lights_toggle": 0x20000,
        "massage_toggle": 0x100,
        "massage_mode_step": 0x200,
        "massage_head_up": 0x800,
        "massage_head_down": 0x800000,
        "massage_foot_up": 0x400,
        "massage_foot_down": 0x1000000,
        "after_reconnect:massage": 0x100,
        "button:massage_wave": 0x10000000,
    }
    for command, word in singles.items():
        assert writes.pop(command) == [(0, keys[word])]
    for ending, duration, count, stops in (("expire", 2000, 20, 2), ("stop", 1375, 14, 4)):
        name = f"lease:{ending}"
        row = rows[name]
        assert (row["call"]["duration_ms"], row["call"]["renew_after_ms"]) == (1200, 800)
        assert (row["before_release"], row["ended_ms"]) == (count, duration)
        assert writes.pop(name) == [(i * 100, keys[2]) for i in range(count)] + [
            (duration + i * 7, _ZERO) for i in range(stops)
        ]
    fault = rows["fault:link_loss"]
    assert {name for name, row in rows.items() if row.get("intended")} == {"fault:link_loss"}
    assert (fault["elapsed_ms"], fault["error"], fault["detail"]) == (
        200,
        "BedNotConnectedError",
        _DISCONNECTED,
    )
    assert writes.pop("fault:link_loss") == [(0, keys[4]), (100, keys[4])]
    clocks = (
        ("e780017e0002030415fb", "e780017e061002140ce1")
        if falcon
        else ("e780017e0002030412fe", "e780017e0610021409e4")
    )
    assert writes.pop("sync_clock") == [(0, clocks[instant])]
    assert writes.pop("alarm:enable") == [
        (0, ("e780017e00020304050b", "e780017e0610021338b6")[instant]),
        (107, _SET[instant]),
        (114, _ZERO),
    ]
    assert writes.pop("alarm:clear") == [(0, _CLEAR), (7, _CLEAR), (14, _ZERO)]
    # Flat runs on by itself, so Stop presses a motor key first.
    assert writes.pop("stop:running_flat") == [
        (0, keys[0x08000000]), (7, keys[1]), (107, keys[1]), (114, _ZERO), (121, _ZERO),
    ]
    for name in ("button:falcon_refresh_alarm", "after_reconnect:alarm", "alarm:read_clear"):
        assert writes.pop(name) == [(0, _QUERY)]
    assert not writes


@pytest.mark.parametrize("sid", _CASES)
@pytest.mark.parametrize("instant", [0, 1])
def test_notifications_are_bound_to_delivered_commands(sid: str, instant: int) -> None:
    snapshot = wire_store.load(family=_FAMILY)
    case = snapshot["scenarios"][sid]
    trace = wire_contract.timeline(case, snapshot["chars"], instant)
    app = case["info"]["bed_type"]
    head, foot, timer, wave, vector = {
        "ortho_falcon": (3, 1, 20, 3, "notify16"),
        "ortho_falcon_102": (2, 3, 20, 2, "notify-16"),
        "ortho_titan": (2, 3, 30, 3, "status-16"),
        "ortho_titan_10": (3, 2, 30, 4, "V29"),
    }[app]
    first = next(v for v in json.loads((_PATH / _FILES[app]).read_text()) if v["id"] == vector)
    sample = (
        first["inputs"]["synthetic_received_chunks"][0]
        if vector == "V29"
        else first["expected_bytes"]
    )
    assert trace.device[0][4] == bytes.fromhex(sample).hex()
    next_timer = 30 if timer == 20 else 10
    levels = {
        "massage_toggle": (timer, head, foot, wave),
        "massage_foot_down": (timer, head, foot - 1, wave),
        "massage_foot_up": (timer, head, foot, wave),
        "massage_head_down": (timer, head - 1, foot, wave),
        "massage_head_up": (timer, head, foot, wave),
        "massage_mode_step": (next_timer, head, foot, wave),
        "after_reconnect:massage": (0, 0, 0, -1),
    }
    levels["button:massage_wave"] = (next_timer, head, foot, wave - 1)
    alarms = {
        "button:falcon_refresh_alarm": _CLEAR,
        "after_reconnect:alarm": _SET[instant],
        "alarm:read_clear": _CLEAR,
    }
    states: dict[int, dict[str, object]] = defaultdict(dict)
    for at, event, kind, key, value in trace.published:
        assert at == trace.device[event - 1][0]
        assert kind == ("diagnostic" if key == "massage_wave_raw" else "state")
        states[event][key] = value
    split = 21 if app == "ortho_titan_10" else 20
    link = 0
    for i, (at, trigger, kind, uuid, payload, subscription) in enumerate(trace.device, 1):
        state = states.pop(i)
        if kind == "disconnect":
            assert at == case["commands"]["fault:link_loss"]["at_ms"] + 155
            assert len(state) == 9 and set(state.values()) == {None}
            link += 1
            continue
        op = trace.operations[trigger - 1]
        assert kind == "notify" and uuid == _RX and subscription == link
        assert at == op.at_ms + 7
        name = op.command
        if name in alarms:
            assert op.payload.hex() == _QUERY and payload == alarms.pop(name)
            enabled = name == "after_reconnect:alarm"
            assert state["falcon_alarm_enabled"] is enabled
            assert state["falcon_alarm_time"] == ("03:04" if enabled else None)
            assert state["alarm_weekdays"] == (
                [("saturday", "thursday")[instant]] if enabled else []
            )
            assert state["alarm_wake_action"] == ("massage" if enabled else "none")
            assert len(state) == 5
            continue
        if name == "massage_mode_step" or "wave" in name:
            if name != "massage_mode_step" and app in ("ortho_falcon_102", "ortho_titan"):
                assert len(payload) == 46 and payload.startswith("f4fe16")
            elif app == "ortho_titan_10" and name == "button:massage_wave" and len(payload) != 4:
                # The V32 direct status and new tail reuse the timer's prefix.
                assert payload == "00000000000000800100" and state == {"massage_wave_raw": 4}
                assert trace.device[i][1] == trigger and trace.device[i][4] == "0300"
                continue
            elif len(payload) == 2 * split:
                assert payload.startswith("f4fe16") and set(state) == {"massage_wave_raw"}
                assert trace.device[i][1] == trigger
                continue
            else:
                assert len(payload) == 2 * (23 - split) and trace.device[i - 2][1] == trigger
        else:
            assert len(payload) == 32
        minutes, top, bottom, raw = levels.pop(name)
        assert state == {
            "falcon_massage_timer": minutes,
            "falcon_massage_on": bool(top or bottom),
            "massage_head_intensity": top,
            "massage_foot_intensity": bottom,
            "falcon_massage_wave": raw if raw > 0 else None,
            "massage_wave_raw": raw,
        }
    assert not levels and not states and not alarms and link == 1


@pytest.mark.parametrize("sid", _FILES)
async def test_stale_alarm_survives_validation_but_fails_replay(sid: str) -> None:
    snapshot = wire_store.load(family=_FAMILY)
    assert await wire_snapshot.replay(snapshot, [sid], require_full=True) == {}
    reports = [
        event
        for event in snapshot["scenarios"][sid]["info"]["device"]
        if event[4].startswith("ed8003")
    ]
    assert [event[4] for event in reports] == [_CLEAR, _SET[0], _CLEAR]
    reports[2][4] = reports[1][4]
    failures = await wire_snapshot.replay(snapshot, [sid], require_full=True)
    assert "published" in failures[sid]
