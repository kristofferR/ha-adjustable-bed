"""A112 OKIN smart remote 2.1 (23) handset literals and synthetic LED feedback."""

import json
from collections import defaultdict
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.okin_remote_bts import build

_FAMILY = "okin_remote_bts"
_SERVICE = "62741523-52f9-8864-b1ab-3b3a8d65950b"
_TX = "62741525-52f9-8864-b1ab-3b3a8d65950b"
_LED = "62741625-52f9-8864-b1ab-3b3a8d65950b"
_MARKER = "00001721-0000-1000-8000-00805f9b34fb"
_QUERY = "90311625-25fa-3346-12ef-3cfb7a2556ac"
_RANGE = "90311725-25fa-3346-12ef-3cfb7a2556ac"
_FAULT = "fault:link_loss"
_AGAIN = "reconnect:fault:link_loss"
_VECTORS = json.loads((Path(__file__).parent / "fixtures/okin_remote_bts_vectors.json").read_text())
_CASES = {
    "okin_remote_bts": ("bedding-all", "compact"),
    "okin_remote_bts:legacy": ("bedding-all", "legacy"),
    "okin_remote_bts:76691": ("76691", "compact"),
    "okin_remote_bts:seating": ("84582", "compact"),
}
_MOTORS = {
    "back": (1, 2),
    "legs": (4, 8),
    "head": (16, 32),
    "feet": (64, 128),
    "combined": (0x55, 0xAA),
}
_ACCESSORIES = {
    "massage_mode_1": 0x20000000,
    "massage_mode_2": 0x40000000,
    "massage_mode_3": 0x80000000,
    "massage_off": 0x400,
    "massage_head_up": 0x800,
    "massage_head_down": 0x800000,
    "massage_foot_up": 0x400000,
    "massage_foot_down": 0x1000000,
    "massage_toggle": 0x200000,
    "massage_wave": 0x4000000,
    "sync": 0x100,
    "outlet": 0x200,
    "lock": 0x8000000,
}


def _press(frame: str, idle: str, release: int = 90, ticks: int = 1) -> list[tuple[int, str]]:
    # With a simulated 7 ms write, the first tick starts as soon as the press finishes.
    return [
        (0, frame),
        *((7 + 90 * i, frame) for i in range(ticks)),
        (release, idle),
        *((7 + 90 * i, idle) for i in range(ticks, ticks + 10)),
    ]


@pytest.mark.parametrize("instant", (0, 1))
@pytest.mark.parametrize("sid", _CASES)
def test_handset_wire(sid: str, instant: int) -> None:
    data = wire_store.load(family=_FAMILY)
    case = data["scenarios"][sid]
    wire_store.require_full(case)
    info = case["info"]
    delta = info["second"] if instant else {}
    rows = dict(wire_contract.ordered(case["commands"], delta.get("commands", {})))
    trace = wire_contract.timeline(case, data["chars"], instant)
    handset, framing = _CASES[sid]
    compact = framing == "compact"
    full, seating = handset == "bedding-all", handset == "84582"
    assert info["setup"]["protocol_variant"] == handset
    assert not info["time_controls"] and not delta.get(
        "interrupted_writes", info.get("interrupted_writes")
    )
    frames = {int(word, 16): frame for word, frame in _VECTORS["frames"][framing].items()}
    idle = frames[0]
    writes = defaultdict(list)
    setup = defaultdict(list)
    for op in trace.operations:
        delay = op.at_ms - rows[op.command]["at_ms"]
        if op.characteristic == _TX:
            assert op.kind is compact
            writes[op.command].append((delay, op.payload.hex()))
        else:
            setup[op.command].append((delay, op.characteristic, op.kind, op.payload.hex()))

    expected = [(0, _LED, "notify", "")]
    if compact:
        expected = [
            (0, _RANGE, "notify", ""),
            (0, _QUERY, True, _VECTORS["css_startup"]),
            (7, _LED, "notify", ""),
            *(
                (7, f"0000{key}-0000-1000-8000-00805f9b34fb", "read", "")
                for key in ("2a29", "2a29", "2a24", "2a25", "2a27", "2a26", "2a28")
            ),
        ]
    assert setup == ({"connect": expected, _AGAIN: expected} if full else {"connect": expected})
    group = next(g for g in _VECTORS["layout_groups"] if handset in g["items"].split())
    allowed = {frames[int(key, 16)] for key in group["masks"].split()}
    assert {frame for sequence in writes.values() for _, frame in sequence} == allowed | {idle}
    assert writes["stop_all"] == [(0, idle)]

    errors = {"memory_program_1"}
    motors = {"neck": (16, 32), "combined": (0x55, 0xAA)} if seating else _MOTORS
    if seating:
        errors.update(("preset_flat", "memory_recall_1", "lights_toggle"))
    if not full:
        for motor in ("head", "feet", "back", "legs") if seating else ("head", "feet"):
            errors.update((f"{motor}_up", f"{motor}_down"))
            assert f"cover:{motor}_open" not in rows
    for motor, (up, down) in motors.items():
        if frames[up] not in allowed:
            continue
        for direction, action, frame in (
            ("up", "open", frames[up]),
            ("down", "close", frames[down]),
        ):
            tap = _press(frame, idle)
            assert writes[f"cover:{motor}_{action}"] == tap
            assert writes[f"stop:{motor}_{action}"] == [*tap, (914, idle)]
            assert writes[f"hold_{motor}_{direction}"] == _press(frame, idle, 1004, 12)
            if motor not in ("neck", "combined"):
                assert writes[f"{motor}_{direction}"] == tap
    if not seating:
        for name, mask in (
            ("preset_flat", 0x10000000),
            ("lights_toggle", 0x20000),
            ("button:save_memory", 0x10000),
        ):
            assert writes[name] == _press(frames[mask], idle)
        assert "hold_save_memory" not in rows
        for slot, mask in enumerate((0x1000, 0x2000, 0x4000) if full else (0x1000,), 1):
            errors.add(f"memory_program_{slot}")
            assert writes[f"memory_recall_{slot}"] == _press(frames[mask], idle)
            assert (
                writes[f"hold_memory_{slot}"]
                == writes[f"recall_memory_{slot}"]
                == _press(frames[mask], idle, 1004, 12)
            )
    if full:
        for name, mask in _ACCESSORIES.items():
            assert writes[f"button:okin_remote_bts_{name}"] == _press(frames[mask], idle)
            assert writes[f"hold_{name}"] == _press(frames[mask], idle, 1004, 12)
    for name in errors:
        assert rows[name]["error"] == "ServiceValidationError" and not rows[name]["writes"]

    axis = "neck" if seating else "back"
    for key, end, count in (("lease:expire", 2000, 24), ("lease:stop", 1375, 17)):
        row = rows[key]
        assert row["call"]["mode"] == "stream"
        assert row["call"]["move"]["args"] == [f"{axis}_up", 30000]
        assert (row["call"]["duration_ms"], row["call"]["renew_after_ms"]) == (1200, 800)
        assert (row["ended_ms"], row["before_release"]) == (end, count)
        assert writes[key] == _press(frames[motors[axis][0]], idle, end, count - 1)
    assert rows["tap:early_release"]["call"]["args"] == [f"{axis}_up", 3]
    assert writes["tap:early_release"] == [
        (0, frames[motors[axis][0]]),
        (7, idle),
        *((14 + 90 * i, idle) for i in range(11)),
    ]
    if full:
        assert rows["probe:held_release"]["call"]["args"] == ["back_up", 200]
        assert writes["probe:held_release"] == _press(frames[1], idle, 200, 3)
        errors.add(_FAULT)
        fault = rows[_FAULT]
        assert fault["call"]["args"] == ["back_down", 1000]
        assert fault["error"] == "BedNotConnectedError" and fault["elapsed_ms"] == 187
        assert writes[_FAULT] == [(t, frames[2]) for t in (0, 7, 97)]
        assert [
            fault["at_ms"] + 150,
            f"before:{_FAULT}",
            "disconnect",
            "-",
            "",
            "link_loss",
        ] in trace.device
        assert rows[_AGAIN]["at_ms"] == fault["at_ms"] + 187
        assert rows[_AGAIN]["handles"][:2] == [[258, _TX], [259, _LED]]
        assert writes["after_reconnect:light"] == _press(frames[0x20000], idle)
    assert {k for k, v in rows.items() if v.get("intended")} == errors
    _check_feedback(trace, handset, framing)


def _check_feedback(trace: wire_contract.Timeline, handset: str, framing: str) -> None:
    compact = framing == "compact"
    samples = {record["id"]: record["bytes"] for record in _VECTORS["notifications"]}
    diagnostics = defaultdict(dict)
    for _, n, kind, key, value in trace.published:
        assert kind == "diagnostic"
        diagnostics[n][key] = value
    initial = diagnostics[9 if compact else 1]
    assert initial["frame_format"] == framing
    assert initial["device_information"] == (
        {
            "firmware": "F2",
            "hardware": "H1",
            "manufacturer": "Demo",
            "model": "Model-1",
            "software": "S3",
        }
        if compact
        else {}
    )
    reports = {}
    for n, (at, source, kind, uuid, value, *index) in enumerate(trace.device, 1):
        if kind != "notify":
            continue
        op = trace.operations[source - 1]
        if uuid == _RANGE:
            assert (op.characteristic, op.payload, at, value) == (
                _QUERY,
                b"\x01\x02",
                op.at_ms + 7,
                samples["in-css-range-signed"],
            )
            assert compact and initial["css_range"] == -42
            continue
        assert uuid == _LED
        if op.kind == "notify":
            assert op.characteristic == _LED
            if handset == "bedding-all":
                assert value == samples[f"in-{framing}-snapshot-odd"]
            continue
        assert op.characteristic == _TX and at == op.at_ms + 7
        assert op.command not in reports
        reports[op.command] = (value, diagnostics[n])
        if op.command == "after_reconnect:light":
            assert index == [3 if compact else 1]
    if handset == "84582":
        assert reports["cover:neck_open"] == (
            "040604000000",
            {"app_indicators": {"movement": True}},
        )
        assert reports["cover:neck_close"] == (
            "040704000000",
            {"app_indicators": {"movement": False}},
        )
        return

    header = "04" if compact else "e5fe"
    for key, suffix, icon in (
        ("memory_recall_1", "0600001000", "memory_1"),
        ("recall_memory_1", "0700001000", "memory_1"),
        ("lights_toggle", "0600020000", "light"),
        ("hold_light", "0700020000", "light"),
        ("button:save_memory", "0600010000", "save_memory"),
    ):
        payload, publication = reports[key]
        assert payload == header + suffix
        assert publication["app_indicators"][icon] is suffix.startswith("06")
    if handset == "bedding-all":
        assert initial["massage_indicator_status"] == 255
        for key, suffix in (("sync", "10000000"), ("lock", "04000000"), ("outlet", "00000200")):
            payload, publication = reports[f"hold_{key}"]
            assert payload == header + "06" + suffix and publication["app_indicators"][key]
        snapshot = "090b" if compact else "eafe0b"
        for key, suffix, status in (("mode_3", "0802700003", 3), ("off", "0002700000", 0)):
            payload, publication = reports[f"hold_massage_{key}"]
            assert payload == snapshot + "ffffffff" + suffix
            assert publication["massage_indicator_status"] == status
            assert publication["app_indicators"]["massage_mode_3"] is (status == 3)
        payload, fresh = reports["after_reconnect:light"]
        assert payload == header + "0600020000" and fresh["app_indicators"]["light"]
        assert (
            not fresh["app_indicators"]["save_memory"] and fresh["massage_indicator_status"] == 255
        )


def _route(sid: str) -> Route:
    case, layout = wire_inputs.case(sid)
    return Route(case.bed_type, case.protocol_variant, "any", layout, case.entry_data)


def test_exact_handset_and_control_roles() -> None:
    route = _route("okin_remote_bts:seating")
    recipe = build(route)
    assert recipe and not build(replace(route, variant="unconfirmed"))
    detail = "Choose a control available on the configured handset."
    assert recipe.bed.intended("back_up", "ServiceValidationError", detail, declared=False)
    assert not recipe.bed.intended("hold_neck_up", "ServiceValidationError", detail, declared=False)
    assert not recipe.bed.intended("back_up", "ServiceValidationError", detail, declared=True)
    assert not recipe.bed.intended(
        "back_up", "ServiceValidationError", detail + "!", declared=False
    )
    for uuid in (_TX, _LED, _RANGE, _QUERY):
        props = route.layout["properties"]
        original = props[uuid]
        props[uuid] = []
        assert build(route) is None
        del props[uuid]
        assert build(route) is None  # This layout's wildcard is read only.
        props[uuid] = original
    route.layout["services"][_SERVICE].remove(_TX)
    route.layout["services"]["another"] = [_TX]
    assert build(route) is None


def test_legacy_requires_the_entire_release_before_another_key() -> None:
    route = _route("okin_remote_bts:legacy")
    route.layout["services"]["another"] = [_MARKER]
    route.layout["properties"].clear()
    recipe = build(replace(route, variant="76691"))
    assert recipe
    bed, notify = recipe.bed, Mock()
    bed.respond("subscribe", _LED, b"", 0, notify)

    def send(frame: str) -> None:
        bed.respond("write", _TX, bytes.fromhex(frame), 0, notify)

    for bad in ("040200000001", "e5fe160000000104", "e5fe1600000010f6", "e5fe1600002000e6"):
        with pytest.raises(ValueError):
            send(bad)
    send("e5fe160000000105")
    send("e5fe160000000105")
    for _ in range(10):
        send("e5fe160000000006")
    with pytest.raises(ValueError, match="before neutral"):
        send("e5fe160000000204")
    with pytest.raises(ValueError, match="release"):
        bed.respond("before", "-", b"", 0, notify)
    send("e5fe160000000006")
    bed.respond("before", "-", b"", 0, notify)


async def test_handset_requires_receiver_confirmation() -> None:
    case, layout = wire_inputs.case(_FAMILY)
    capture = await wire_snapshot.capture_scenario(
        replace(case, entry_data={}), layout, family=_FAMILY
    )
    assert capture["build_error"] == (
        "BedNotConnectedError: Confirm this exact Bluetooth receiver and choose its handset layout in setup."
    )
    assert not capture["commands"] and not capture["device"]


async def test_stale_massage_snapshot_changes_replay() -> None:
    data = wire_store.load(family=_FAMILY)
    assert not await wire_snapshot.replay(data, [_FAMILY], require_full=True)
    events = data["scenarios"][_FAMILY]["info"]["device"]
    earlier = next(event for event in events if event[4] == "090bffffffff2002700001")
    target = next(event for event in events if event[4] == "090bffffffff0802700003")
    assert earlier[0] < target[0]
    target[4] = earlier[4]
    failures = await wire_snapshot.replay(data, [_FAMILY], require_full=True)
    assert failures[_FAMILY].startswith("published at ")
