"""Both key tables verified separately against A104 and corrected A117, version 2.1."""

import asyncio
from dataclasses import replace
from pathlib import Path

import pytest

from scripts import wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.flex_remote import build
from scripts.wire_contract import ordered, read_json, timeline

_KEY = "62741525-52f9-8864-b1ab-3b3a8d65950b"
_LED = "62741625-52f9-8864-b1ab-3b3a8d65950b"
_CSS = "90311625-25fa-3346-12ef-3cfb7a2556ac"
_RANGE = "90311725-25fa-3346-12ef-3cfb7a2556ac"
_DIS = [
    f"00002a{suffix}-0000-1000-8000-00805f9b34fb"
    for suffix in ("29", "29", "24", "25", "27", "26", "28")
]
_VALUES = dict(zip(_DIS[1:], (b"Wire", b"Bench", b"", b"H1", b"F2", b"S3"), strict=True))
_AGAIN = "reconnect:fault:link_loss"
_CASES = {
    "flex_remote": ("flex", False),
    "flex_remote:k1": ("flex", True),
    "aireloom_remote": ("aireloom", False),
    "aireloom_remote:p2": ("aireloom", True),
}
_VECTORS = read_json(Path(__file__).parent / "fixtures/flex_remote_vectors.json")


@pytest.mark.parametrize("instant", (0, 1))
def test_key_masks_overlap_release_and_reconnection(instant: int) -> None:
    snapshot = wire_store.load(family="flex_remote")
    assert snapshot["scenarios"].keys() == _CASES.keys()
    for sid, (brand, k1) in _CASES.items():
        case = snapshot["scenarios"][sid]
        wire_store.require_full(case)
        info = case["info"]
        rows = dict(ordered(case["commands"], info["second"]["commands"] if instant else {}))
        trace = timeline(case, snapshot["chars"], instant)
        assert not info.get("interrupted_writes") and not info["time_controls"]
        for key in ("connect", _AGAIN):
            assert [
                (t - rows[key]["at_ms"], uuid, mode, data.hex())
                for t, name, uuid, mode, data in trace.operations
                if name == key
            ] == [
                (0, _RANGE, "notify", ""),
                (0, _CSS, k1, "0102"),
                (7, _LED, "notify", ""),
                *((7, uuid, "read", "") for uuid in _DIS),
            ]
        assert rows[_AGAIN]["handles"][:2] == [[258, _KEY], [259, _LED]]
        writes = {name: [] for name in rows}
        for t, name, uuid, mode, data in trace.operations:
            if name not in ("connect", _AGAIN):
                assert uuid == _KEY and mode is (not k1)
                writes[name].append((t - rows[name]["at_ms"], data.hex()))
        for key in ("head_up", "feet_down", "preset_flat", "memory_program_1", "memory_recall_1"):
            assert rows[key]["intended"] and not writes[key]
        frames = {name: row[1 + k1] for name, row in _VECTORS["keys"].items()}
        zero = frames["release"]
        for key, movement in (
            ("back_up", "back_up"),
            ("back_down", "back_down"),
            ("legs_up", "legs_up"),
            ("legs_down", "legs_down"),
            ("cover:combined_open", "combined_up"),
            ("cover:combined_close", "combined_down"),
            ("after_reconnect:legs_down", "legs_down"),
        ):
            assert writes[key] == [
                *((t, frames[movement]) for t in (0, 7, 97)),
                *((t, zero) for t in (180, *range(187, 998, 90))),
            ]
        together, remaining = [row[3 + k1] for row in _VECTORS["combined"]]
        up = frames["back_up"]
        assert writes["overlap:back_and_legs"] == [
            *((t, up) for t in (0, 7, 97)),
            (120, together),
            (210, together),
            *((t, remaining) for t in (300, 307, 397, 487)),
            *((t, zero) for t in (520, *range(577, 1388, 90))),
        ]
        for key in ("lock", "outlet", "light"):
            assert writes[f"button:{brand}_{key}"] == [
                (0, frames[key]),
                (7, frames[key]),
                *((t, zero) for t in (90, *range(97, 908, 90))),
            ]
        if brand == "aireloom":
            for key in ("light:already_on", "switch:aireloom_outlet=on", "outlet:already_off"):
                assert rows[key]["status"] == "no_writes" and not writes[key]
            for key in ("lights_toggle", "lights_on", "lights_off"):
                assert writes[key] == writes["button:aireloom_light"]
            for key in ("switch:aireloom_outlet=off", "outlet:on_after_off"):
                assert writes[key] == writes["button:aireloom_outlet"]
        for end, duration, pulses, next_tick in (
            ("expire", 2000, 24, 2077),
            ("stop", 1375, 17, 1447),
        ):
            key = f"lease:{end}"
            row = rows[key]
            assert row["call"]["mode"] == "stream"
            assert (row["call"]["duration_ms"], row["call"]["renew_after_ms"]) == (1200, 800)
            assert (row["ended_ms"], row["before_release"]) == (duration, pulses)
            assert writes[key] == [
                (0, up),
                *((t, up) for t in range(7, duration, 90)),
                (duration, zero),
                *((t, zero) for t in range(next_tick, next_tick + 900, 90)),
            ] + ([(2264, zero)] if end == "stop" else [])
        fault = rows["fault:link_loss"]
        assert fault["intended"] and fault["elapsed_ms"] == 97
        assert writes["fault:link_loss"] == [(0, up), (7, up)]
        assert rows[_AGAIN]["at_ms"] == fault["at_ms"] + 97
        assert [
            fault["at_ms"] + 50,
            "before:fault:link_loss",
            "disconnect",
            "-",
            "",
            "link_loss",
        ] in trace.device


@pytest.mark.parametrize("instant", (0, 1))
def test_reports_follow_their_request_and_publish_indicator_changes(instant: int) -> None:
    snapshot = wire_store.load(family="flex_remote")
    for sid, (brand, k1) in _CASES.items():
        case = snapshot["scenarios"][sid]
        trace = timeline(case, snapshot["chars"], instant)
        aireloom = brand == "aireloom"
        group = "movement_group" if aireloom else "lock"
        reports = {}
        for index, (at, trigger, kind, uuid, frame, *subscription) in enumerate(trace.device, 1):
            state = {
                key: value
                for t, n, ch, key, value in trace.published
                if (t, n, ch) == (at, index, "state")
            }
            if kind == "disconnect":
                assert state == (
                    {"under_bed_lights_on": None, "aireloom_outlet_on": None} if aireloom else {}
                )
                continue
            op = trace.operations[trigger - 1]
            if kind == "value":
                assert (at, uuid) == (op.at_ms, op.characteristic) and uuid in _DIS
                assert bytes.fromhex(frame) == _VALUES[uuid]
                continue
            assert kind == "notify"
            if uuid == _RANGE:
                assert op.payload.hex() == "0102" and at == op.at_ms + 7
                assert frame == ("0103f4" if aireloom else "0103fe")
                assert subscription == [2 if op.command == _AGAIN else 0]
                continue
            assert uuid == _LED and subscription == [3 if op.command == _AGAIN else 1]
            assert at == op.at_ms + (0 if op.kind == "notify" else 7)
            assert op.command not in reports  # Held repeats must not toggle again.
            reports[op.command] = frame
            diag = {
                key: value
                for _, n, ch, key, value in trace.published
                if (n, ch) == (index, "diagnostic")
            }
            if op.command in ("connect", _AGAIN):
                assert diag["wire_mode"] == ("K1" if k1 else "K0")
                assert diag["css_range_raw"] == (-12 if aireloom else -2)
                assert diag["device_information"] == {
                    "manufacturer": "Wire",
                    "model": "Bench",
                    "hardware": "H1",
                    "firmware": "F2",
                    "software": "S3",
                }
                assert diag["app_indicators"] == {
                    "light": aireloom or op.command == _AGAIN,
                    "outlet": op.command == _AGAIN,
                    group: op.command == _AGAIN,
                }
            if op.command.startswith("button:"):
                assert diag["app_indicators"] == {
                    "light": op.command.endswith("_light"),
                    "outlet": True,
                    group: not op.command.endswith("_outlet"),
                }
                if op.command.endswith("_lock"):
                    assert diag["key_status_raw"] == 0x81
            if not aireloom:
                assert not state
            elif op.command in ("connect", _AGAIN) or op.command.endswith("_lock"):
                assert state == {
                    "under_bed_lights_on": not op.command.endswith("_lock"),
                    "aireloom_outlet_on": op.command != "connect",
                }
            elif "outlet" in op.command:
                assert state == {"aireloom_outlet_on": op.command != "switch:aireloom_outlet=off"}
            else:
                assert state == {
                    "under_bed_lights_on": op.command in ("lights_on", "button:aireloom_light")
                }
        initial = (
            ("060b020000020000" if k1 else "e7fe0b020000020000")
            if aireloom
            else ("050b02060406a5" if k1 else "e6fe0b02060406a5")
        )
        assert reports["connect"] == initial
        assert reports[f"button:{brand}_outlet"] == ("0308000200" if k1 else "e4fe08000200")
        assert reports[f"button:{brand}_lock"] == (
            "090b040002000400020081" if k1 else "eafe0b040002000400020081"
        )
        assert reports[f"button:{brand}_light"] == ("0306020000" if k1 else "e4fe06020000")
        assert reports[_AGAIN] == ("090b040202000402020081" if k1 else "eafe0b040202000402020081")


def test_marker_roles_and_release_are_local_to_the_selected_service() -> None:
    _, layout = wire_inputs.case("flex_remote")
    _, css_service, dis = layout["services"].keys()
    layout["services"].pop(css_service)
    layout["services"][dis] = ["00001721-0000-1000-8000-00805f9b34fb"]
    route = Route("flex_remote", None, "renamed", layout, {})
    layout["properties"] = {"*": ["notify", "write"], _KEY: []}
    assert build(route) is None
    del layout["properties"][_KEY]
    recipe = build(route)
    assert recipe
    bed = recipe.bed

    def send(action: str, data: str = "") -> None:
        bed.respond(
            action, _LED if action == "subscribe" else _KEY, bytes.fromhex(data), 0, lambda *_: None
        )

    send("subscribe")
    for invalid in ("040200000001", "e5fe160000000104"):
        with pytest.raises(ValueError, match="format or checksum"):
            send("write", invalid)
    send("write", "e5fe160000000105")
    # Replace Back up with Back down on the next tick.
    send("write", "e5fe160000000204")
    with pytest.raises(ValueError, match="without release"):
        send("write", "e5fe160002000004")
    with pytest.raises(ValueError, match="missing Flex zero"):
        send("before")
    send("write", "e5fe160000000006")
    send("before")
    assert (
        bed.intended(
            "back_up",
            "ServiceValidationError",
            "Contract Test Bed does not support Head.",
            declared=False,
        )
        is None
    )
    layout["properties"][_KEY] = ["write", "write-without-response"]
    assert build(route) is None
    aireloom = replace(route, bed_type="aireloom_remote")
    assert build(aireloom)
    layout["descriptors"][_LED] = []
    assert build(aireloom) is None


@pytest.mark.parametrize("sid", ("flex_remote", "aireloom_remote:p2"))
def test_file_only_replay_rejects_a_stale_snapshot_after_reconnect(sid: str) -> None:
    snapshot = wire_store.load(family="flex_remote")
    events = snapshot["scenarios"][sid]["info"]["device"]
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire_snapshot.replay(snapshot, [sid], require_full=True)) == {}
        first, *_, last = [event for event in events if event[3] == _LED]
        last[4] = first[4]
        failures = runner.run(wire_snapshot.replay(snapshot, [sid], require_full=True))
    assert failures[sid].startswith("published at")
