"""Independent Dorsal 1.0.4 and ROOMI bed 1.0.3 exchanges at both capture clocks."""

from __future__ import annotations

import asyncio
from collections import defaultdict

import pytest

from scripts import wire_contract, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.dorsal import Dorsal, build
from tests import dorsal_vectors, roomi_vectors
from tests.richmat_key_tables import all_off

_FAMILY = "dorsal"
_S655 = "roomi_s655_plus"
_CASES = {
    "dorsal": ("CPRN", False),
    "dorsal:cprn:n1": ("CPRN", True),
    "dorsal:corn": ("CORN", True),
    "dorsal:corn:w1": ("CORN", False),
    "dorsal:a0rm:n1": ("A0RM", True),
    "dorsal:a0rm:w1": ("A0RM", False),
    "dorsal:restored": ("A3RM", True),
    "dorsal:restored:w1": ("A3RM", False),
    "dorsal:x1rm": ("X1RM", False),
    "dorsal:roomi": ("roomi", True),
    "dorsal:roomi_s655_plus": (_S655, False),
    "dorsal:roomi_s655_plus:n1": (_S655, True),
}
_DELAYED = {"dorsal", "dorsal:corn", "dorsal:restored", "dorsal:roomi"}
_NO_SYNC = {"set_synchro_on", "set_synchro_off"}
_REFUSALS = {
    "CPRN": {"preset_tv", "memory_recall_1", "memory_program_1"},
    "CORN": {"preset_flat", "preset_tv"},
    "A0RM": {"lights_toggle", *_NO_SYNC},
    "A3RM": {"preset_anti_snore", *_NO_SYNC},
    "X1RM": {"preset_tv", "memory_recall_1", "memory_program_1", "lights_toggle", *_NO_SYNC},
    "roomi": {"preset_tv", *_NO_SYNC},
    _S655: _NO_SYNC,
}
_W1 = (
    "0000fee9-0000-1000-8000-00805f9b34fb",
    "d44bc439-abfd-45a2-b575-925416129600",
    "d44bc439-abfd-45a2-b575-925416129601",
)
_N1 = tuple(f"6e40000{n}-b5a3-f393-e0a9-e50e24dcca9e" for n in (1, 2, 3))
_CHANGED = "00002a05-0000-1000-8000-00805f9b34fb"
_OFF = "6e200903010200009d"
_ON = "6e200903010200019e"
type Frames = dict[str, list[tuple[int, str]]]


def _hold(key: str, stop: str) -> list[tuple[int, str]]:
    return [*((t, key) for t in range(100, 1100, 100)), (1007, stop)]


def _roomi_buttons(writes: Frames, *, fixed: bool, raw: bool) -> None:
    # Check the embedded page against Dorsal's own 30 literals. S655 Plus
    # has a separate manual, with its own P1 and P2 expectations.
    buttons = {
        "MotorReset": "preset_flat",
        "BedLight": "lights_toggle",
        "ZeroGravity": "preset_zero_g",
        "AntiSnoring": "preset_anti_snore",
        "ReadingPosition": "button:roomi_ReadingPosition" if fixed else "preset_tv",
        "RelaxPosition": "button:roomi_RelaxPosition",
        "MemoryPosition1": "memory_recall_1",
        "MemoryPosition2": "memory_recall_2",
        **{f"Massage{m}MinuteTimer": f"massage_timer_{m}" for m in (10, 20, 30)},
    }
    index = int(fixed or not raw)
    stop = "6e01006edd" if fixed else roomi_vectors.STOP[index].replace(" ", "")
    if fixed:
        assert writes["button:roomi_snore_trigger"] == [(0, "46")]
        assert {frame for seq in writes.values() for _, frame in seq if len(frame) == 10} == {
            frame.replace(" ", "") for _, _, frame in dorsal_vectors.ROOMI
        }
    else:
        assert "button:roomi_snore_trigger" not in writes
    for name, pair in roomi_vectors.CONTROLS.items():
        key = pair[index].replace(" ", "")
        if name.endswith(("Up", "Down")):
            assert writes[f"hold_roomi_{name}"] == _hold(key, stop)
        else:
            command = buttons.get(name, f"button:roomi_{name}")
            assert writes[command] == ([(0, key), (7, stop)] if fixed else [(0, key)])
    for name, pair in roomi_vectors.SAVES.items():
        key = pair[index].replace(" ", "")
        assert writes[f"button:roomi_{name}_save"] == (
            [(0, key), (7, stop)] if fixed else [(0, key)]
        )


def _alarm_exchange(
    raw: bool, writes: Frames, replies: Frames, commands: dict, published: list
) -> None:
    query = (0, "6e2008050100009c")
    delete = (257, "6e200805020102a0")
    if raw:
        before, after = "6e200d0501020200061e023e09", "6e200d0501020200061e023f0a"
        enable, disable = "6e200d0501010200061e023f09", "6e200d0501010200061e023e08"
    else:
        before, after = "6e200f0501030201061e003e2499c8", "6e200f0501030201061e003f2499c9"
        enable, disable = "6e200f0501010201061e003f2499c7", "6e200f0501010201061e003e2499c6"
    assert writes["alarm:enable"] == [query, (257, enable)]
    assert writes["alarm:readback"] == [query]
    assert writes["alarm:disable"] == [query, (257, disable)]
    assert writes["alarm:delete"] == [query, delete]
    assert writes["alarm:empty"] == [query]
    assert replies["alarm:enable"] == replies["alarm:delete"] == [(7, before)]
    assert replies["alarm:readback"] == replies["alarm:disable"] == [(7, after)]
    assert not replies["alarm:empty"]
    changed = commands["alarm:enable"]["at_ms"] + 7
    cleared = commands["alarm:empty"]["at_ms"] + 257
    slots = {at: value["alarm_slots"] for at, _, _, key, value in published if key == "dorsal"}
    assert slots[changed] == [2] and slots[cleared] == []


def _weekly_alarm(writes: Frames, replies: Frames, commands: dict, diagnostics: dict) -> None:
    alarm = commands["alarm:weekly"]["call"]["args"][0]["alarm"]
    assert (alarm["reference_time"], alarm["hour"], alarm["minute"]) == ("local_start", 7, 15)
    assert alarm["enabled"] and alarm["weekdays"] == [0, 2, 4] and alarm["wake_action"] == "zero_g"
    # Product 0592, 07:15 local on Monday, Wednesday and Friday. The
    # low bit enables it. The other slot retains its ff selector and tail.
    query = (0, "6e2008050100009c")
    assert writes["alarm:weekly"] == [query, (257, "6e200d0501010100070f45a9a7")]
    assert writes["alarm:readback"] == writes["alarm:remaining"] == [query]
    assert writes["alarm:delete"] == [query, (257, "6e2008050201019f")]
    assert writes["alarm:disable"] == [query, (257, "6e200e0501010200061eff3e242a")]
    opaque = (7, "6e200e0501020200061eff3f242c")
    assert replies["alarm:weekly"] == [(7, "6e200d0501020100061e46010f"), opaque]
    assert (
        replies["alarm:readback"]
        == replies["alarm:delete"]
        == [(7, "6e200d0501020100070f45a9a8"), opaque]
    )
    assert replies["alarm:disable"] == [opaque]
    assert replies["alarm:remaining"] == [(7, "6e200e0501020200061eff3e242b")]
    assert [value["alarm_slots"] for value in diagnostics.values()][-8:] == [
        [1],
        [1, 2],
        [1],
        [1, 2],
        [1],
        [1, 2],
        [2],
        [2],
    ]


@pytest.mark.parametrize("sid", _CASES)
@pytest.mark.parametrize("instant", (0, 1))
def test_dorsal_exchange(sid: str, instant: int) -> None:
    snapshot = wire_store.load(family=_FAMILY)
    case = snapshot["scenarios"][sid]
    wire_store.require_full(case)
    info = case["info"]
    assert info["time_controls"] == (["alarm"] if sid == "dorsal:x1rm" else [])
    commands = dict(
        wire_contract.ordered(case["commands"], info["second"]["commands"] if instant else {})
    )
    ops, device, published = wire_contract.timeline(case, snapshot["chars"], instant)
    project, raw = _CASES[sid]
    fixed = project == "roomi"
    s655 = project == _S655
    service, tx, rx = _N1 if raw else _W1
    assert [service, [tx, rx]] in info["setup"]["gatt"]["services"]
    subscriptions = []
    writes: Frames = defaultdict(list)
    for op in ops:
        start = commands[op.command]["at_ms"]
        if op.kind == "notify":
            assert op.at_ms == start
            subscriptions.append(op.characteristic)
        else:
            assert op.characteristic == tx and op.kind is (not raw)
            writes[op.command].append((op.at_ms - start, op.payload.hex()))
    assert subscriptions == ([_CHANGED, rx] if raw else [rx, rx] if sid == _FAMILY else [rx])
    query = ["00", "01", "01"] if raw else ["6e02010071", "6e08010178", "6e0a000179"]
    if s655:
        assert writes["connect"] == [(n * 7, packet) for n, packet in enumerate(query)]
    elif fixed:
        assert writes["connect"] == [(0, "00")]
    else:
        assert writes["connect"] == [
            (0, query[0]),
            (307, query[0]),
            (614, query[1]),
            (921, query[2]),
        ]
    assert writes["async_refresh_diagnostics"] == [(0, query[2])]

    replies: Frames = defaultdict(list)
    diagnostics = {(at, index): value for at, index, _, key, value in published if key == "dorsal"}
    for index, (when, trigger, kind, target, packet, _) in enumerate(device, 1):
        if kind == "disconnect":
            continue
        op = ops[trigger - 1]
        assert (kind, target, when) == ("notify", rx, op.at_ms + 7)
        replies[op.command].append((when - commands[op.command]["at_ms"], packet))
        diagnostic = diagnostics[when, index]
        assert diagnostic["project"] == (None if s655 or fixed else project)
        if s655:
            assert diagnostic == {"alarm_slots": [], "project": None}
        elif packet in (_ON, _OFF):
            assert diagnostic["bed_light"] is (packet == _ON)
            assert [when, index, "state", "under_bed_lights_on", packet == _ON] in published
        elif packet == "6e200d01030201006e":
            assert "motor_angle" not in diagnostic and "motor_status" not in diagnostic
        elif packet == "02012c3f6e90391400":
            assert diagnostic["motor_angle"] == [[1, 110], [2, 300]]
            assert diagnostic["motor_status"] == [[2, 1, 20]]
        elif packet.startswith("6e200d0103"):
            value = bytes.fromhex(packet)
            assert len(value) == 13 and sum(value[:-1]) % 256 == value[-1]
            assert diagnostic["motor_angle"] == [
                [1, int.from_bytes(value[7:9])],
                [2, int.from_bytes(value[10:12])],
            ]
        elif packet == "6e09010078":
            assert diagnostic["clock_available"] is True
            assert "light_available" not in diagnostic
        elif packet == "6e0e00037f":
            assert diagnostic["light_available"] is True
    if fixed:
        assert not replies["connect"]
    else:
        assert replies["connect"] == [
            (14 if s655 else 621, "6e09010078"),
            (21 if s655 else 928, "6e0e00037f"),
        ]
    if s655:
        assert len(device) == 2
    elif sid == "dorsal:a0rm:n1":
        assert replies["head_up"] == [(107, "6e200d01030201006e"), (107, "02012c3f6e90391400")]
    else:
        assert replies["head_up"] == [(107, "6e200d01030201006e02012c3f")]

    refused = _REFUSALS[project].copy()
    if sid in _DELAYED:
        refused.update(("lights_on", "lights_off"))
        for name in ("lights_on", "lights_off"):
            assert writes[name] == [(0, query[2])] and not replies[name]
        assert replies["async_refresh_diagnostics"] == [(7, _OFF)]
        assert commands["confirmed:lights_on"]["status"] == "no_writes"
        assert replies["confirmed:lights_off"] == [(7, _OFF)]
    elif project not in ("A0RM", "X1RM") and not s655:
        assert replies["lights_toggle"] == replies["lights_off"] == [(7, _OFF)]
        assert replies["lights_on"] == [(7, _ON)]
    for name in refused:
        assert commands[name]["error"] == "ServiceValidationError"
        assert "expect" not in commands[name]["call"]
    if sid == _FAMILY:
        refused.add("fault:link_loss")
    assert {k for k, row in commands.items() if row.get("intended")} == refused

    stop = "6e" if raw and not fixed else "6e01006edd"
    key = "35" if raw and project == "A3RM" else "24" if raw and not fixed else "6e01002493"
    assert writes["head_up"] == _hold(key, stop)
    # Roomi's app has no all-off key, and A3RM has codes of its own on this box.
    pressed = [] if fixed or s655 or raw and project == "A3RM" else [all_off(stop)]
    moved, held = writes["stop:head_open"][:3], writes["stop:head_open"][3:]
    assert moved == [(100, key), (200, key), (300, stop)]
    assert [frame for _, frame in held] == ([*pressed, stop] if pressed else [])
    assert [frame for _, frame in writes["stop_all"]] == [*pressed, stop]
    for end, deadline in (("expire", 2000), ("stop", 1375)):
        name = f"lease:{end}"
        row = commands[name]
        call = row["call"]
        assert (call["mode"], call["duration_ms"], call["renew_after_ms"]) == ("stream", 1200, 800)
        assert row["ended_ms"] == call["end_after_ms"] == deadline
        split = row["before_release"]
        assert writes[name][:split] == [(t, key) for t in range(100, deadline, 100)]
        assert writes[name][split] == (deadline, stop)
        after = [*pressed, stop] if end == "stop" and pressed else []
        assert [frame for _, frame in writes[name][split + 1 :]] == after
        if not s655:
            (first, a), (second, b) = replies[name]
            assert (first, second) == (107, 1107)
            assert int(b[14:18], 16) == int(a[14:18], 16) + 10
            assert a[18:24] == b[18:24]

    if fixed or s655:
        _roomi_buttons(writes, fixed=fixed, raw=raw)
    elif project == "A0RM":
        # Pillow takes the operand that CORN assigns to lumbar.
        assert writes["cover:pillow_open"] == _hold("3f" if raw else "6e01003fae", stop)
        assert "cover:lumbar_open" not in commands
        assert writes["memory_program_3"] == [(0, "2d" if raw else "6e01002d9c")]
    elif project == "A3RM":
        assert writes["button:c039"] == [(0, "32" if raw else "6e010059c8"), (7, stop)]
        assert writes["lights_toggle"] == [(0, "46" if raw else "6e01003cab"), (7, stop)]
        assert writes["memory_recall_1"] == [(0, "42" if raw else "6e01002e9d")]
        assert writes["feet_down"] == _hold("41" if raw else "6e01002796", stop)
    elif project == "X1RM":
        assert writes["preset_flat"] == [(0, "6e010031a0"), (7, stop)]
        _weekly_alarm(writes, replies, commands, diagnostics)
    else:
        frames = {
            label: (one if raw else framed.replace(" ", ""))
            for label, one, framed in dorsal_vectors.CONTROL
        }
        for name, label in (
            ("preset_zero_g", "Zero gravity / short"),
            ("button:c008_save", "Zero gravity / long"),
            ("preset_anti_snore", "Anti-snore / short"),
            ("button:c007_save", "Anti-snore / long"),
        ):
            assert writes[name] == [(0, frames[label])]
        assert writes["set_synchro_on"] == [(0, frames["Sync on"]), (7, stop)]
        assert writes["set_synchro_off"] == [(0, frames["Sync off"]), (7, stop)]
        if project == "CPRN":
            assert writes["preset_flat"] == _hold(frames["Flat / motor reset"], stop)
            _alarm_exchange(raw, writes, replies, commands, published)
        else:
            for axis, label in (
                ("lumbar", "Lumber"),
                ("pillow", "Pillow"),
                ("head_feet", "Head and foot"),
            ):
                assert writes[f"cover:{axis}_open"] == _hold(frames[f"{label} up"], stop)
                assert writes[f"cover:{axis}_close"] == _hold(frames[f"{label} down"], stop)
            for slot in (1, 2):
                assert writes[f"memory_recall_{slot}"] == [(0, frames[f"Memory {slot} / short"])]
                assert writes[f"memory_program_{slot}"] == [(0, frames[f"Memory {slot} / long"])]

    if sid == _FAMILY:
        fault = commands["fault:link_loss"]
        assert writes["fault:link_loss"] == [(100, key), (200, key)]
        assert (fault["error"], fault["elapsed_ms"]) == ("BedNotConnectedError", 300)
        assert [
            fault["at_ms"] + 250,
            "before:fault:link_loss",
            "disconnect",
            "-",
            "",
            "link_loss",
        ] in device
        assert commands["reconnect:fault:link_loss"]["handles"] == [[258, tx], [259, rx]]
        assert writes["reconnect:fault:link_loss"] == writes["connect"]
        assert replies["reconnect:fault:link_loss"] == replies["connect"]
        assert writes["after_reconnect:head_down"] == writes["head_down"]


def test_probes_release_and_alarm_read_are_required() -> None:
    _, tx, rx = _W1
    bed = Dorsal("cprn", tx, rx, raw=False, changed=False, delay_light=True)
    replies: list[str] = []

    def send(frame: str) -> None:
        bed.respond(
            "write", tx, bytes.fromhex(frame), 0, lambda _, packet: replies.append(packet.hex())
        )

    bed.respond("subscribe", rx, b"", 0, lambda *_: None)
    send("6e02010071")
    with pytest.raises(ValueError, match="startup"):
        send("6e08010178")
    for frame in ("6e02010071", "6e08010178", "6e0a000179"):
        send(frame)
    assert replies == ["6e09010078", "6e0e00037f"]
    for invalid in ("24", "6e01012494", "6e01002494", "6e01003fae", "6e0100006f"):
        with pytest.raises(ValueError):
            send(invalid)
    send("6e01002493")
    with pytest.raises(ValueError, match="before STOP"):
        send("6e010045b4")
    with pytest.raises(ValueError, match="missing"):
        bed.respond("before", "-", b"", 0, lambda *_: None)
    send("6e01006edd")
    with pytest.raises(ValueError, match="read"):
        send("6e200805020102a0")
    send("6e2008050100009c")
    with pytest.raises(ValueError, match="toggle"):
        send("6e200d0501010200061e023f09")  # Valid frame, wrong mode and missing opaque tail.

    error = "ServiceValidationError"
    reason = "The selected Dorsal project does not offer this control."
    assert bed.intended("preset_tv", error, reason, declared=False)
    assert bed.intended("preset_tv", error, reason, declared=True) is None
    assert bed.intended("preset_flat", error, reason, declared=False) is None
    assert bed.intended("preset_tv", error, "different failure", declared=False) is None


def test_only_sampled_products_and_writable_roles() -> None:
    service, tx, rx = _W1
    props = {"*": ["write"], rx: ["notify"]}
    layout = {"services": {service: [tx, rx]}, "properties": props}
    route = Route(_FAMILY, "restored", "test", layout, {"product_type": "A3RM"})
    assert build(route) is not None
    assert build(Route(_FAMILY, "restored", "test", layout, {"product_type": "A4RM"})) is None
    props[tx] = []
    assert build(route) is None
    props[tx] = ["write-without-response"]
    assert build(route) is None
    props[tx] = ["write"]
    layout["services"] = {service: [tx], "other": [rx]}
    assert build(route) is None


def test_replay_detects_a_stale_but_valid_angle_report() -> None:
    snapshot = wire_store.load(family=_FAMILY)
    rows = snapshot["scenarios"][_FAMILY]["info"]["device"]
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire_snapshot.replay(snapshot, [_FAMILY], require_full=True)) == {}
        angles = [row for row in rows if row[4].startswith("6e200d0103")]
        assert angles[0][4] != angles[1][4]
        angles[1][4] = angles[0][4]
        failures = runner.run(wire_snapshot.replay(snapshot, [_FAMILY], require_full=True))
        assert "published" in failures[_FAMILY]


def test_s655_replay_rejects_a_release_in_place_of_a_flat_tap() -> None:
    # S655 has no state consumer. Mutate a write to a different valid command.
    sid = "dorsal:roomi_s655_plus"
    snapshot = wire_store.load(family=_FAMILY)
    commands = snapshot["scenarios"][sid]["commands"]
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire_snapshot.replay(snapshot, [sid], require_full=True)) == {}
        commands["preset_flat"]["writes"][0][3] = commands["stop_all"]["writes"][0][3]
        failures = runner.run(wire_snapshot.replay(snapshot, [sid], require_full=True))
        assert "command preset_flat write 0" in failures[sid]
