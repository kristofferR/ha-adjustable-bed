"""Check each ORE app against its own P1 literals and the selected motor screen."""

from __future__ import annotations

import asyncio
from collections import defaultdict
from dataclasses import replace

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.ore_comfort_bed import OreComfortBed, build
from tests.keeson_vectors import FROZEN_FRAMES

FAMILY = "ore_comfort_bed"
TX = "0000ffe9-0000-1000-8000-00805f9b34fb"
RX = "0000ffe4-0000-1000-8000-00805f9b34fb"
FIRST = "0000ffff-0000-1000-8000-00805f9b34fb"
LAST = "0000fff0-0000-1000-8000-00805f9b34fb"
FOUR = "keeson:okin_comfort_bed:bedding4"
IPHONE = "keeson:dynasty_bases:iphone"
APPS = {
    "americanstar": "com.ore.americanstar 1.0 (1)",
    "avanti_bases": "com.ore.AvantiBases 1.0.5 (7)",
    "bedsense_bases": "com.ore.sfmc2bedsence 1.1 (3)",
    "dynasty_bases": "com.ore.Dynasty 1.0.2 (3)",
    "maxcoil_una": "com.ore.maxcoil 1.1.0 (5)",
    "okin_comfort_bed": "com.ore.okincomfortbed 1.1.6 (8)",
}
CASES = [
    *("keeson:" + name for name in APPS),
    "keeson:americanstar:props_write",
    "keeson:americanstar:props_wwr",
    FOUR,
    IPHONE,
]
RELEASE = "e5fe160000000006"
BACK = ("e5fe160000000105", "e5fe160000000204")
FEET = ("e5fe160000000402", "e5fe1600000008fe")
THIRD = ("e5fe1600000010f6", "e5fe1600000020e6")
LUMBAR = ("e5fe1600000040c6", "e5fe160000008086")
SINGLES = {
    "preset_zero_g": "e5fe160100000104",
    "preset_flat": "e5fe160100000203",
    "memory_recall_1": "e5fe1601000008fd",
    "memory_recall_2": "e5fe1601000009fc",
    "button:ore_comfort_program_zero_g": "e5fe1620000001e5",
    "button:ore_comfort_program_flat": "e5fe1620000002e4",
    "memory_program_1": "e5fe1620000008de",
    "memory_program_2": "e5fe1620000009dd",
    "lights_on": "e5fe1631000001d4",
    "lights_off": "e5fe1631000000d5",
    "massage_timer_10": "e5fe1610000030c6",
    "massage_timer_20": "e5fe1610000031c5",
    "massage_timer_30": "e5fe1610000032c4",
}
LEVELS = {
    "wave": ("e5fe1610000020d6", "e5fe1610000021d5", "e5fe1610000022d4", "e5fe1610000023d3"),
    "head": ("e5fe1610000010e6", "e5fe1610000011e5", "e5fe1610000012e4", "e5fe1610000013e3"),
    "foot": ("e5fe1611000010e5", "e5fe1611000011e4", "e5fe1611000012e3", "e5fe1611000013e2"),
}
OFF = ("e5fe1610000010e6", "e5fe1611000010e5")

type Writes = dict[str, list[tuple[int, str]]]


def _no_reply(uuid: str, frame: bytes) -> None:
    pytest.fail(f"Unexpected ORE reply on {uuid}: {frame.hex()}")


def test_manual_screen_and_paced_release() -> None:
    bed = OreComfortBed("avanti_bases", 2, FIRST)

    def send(frame: str, now: int) -> None:
        assert bed.respond("write", TX, bytes.fromhex(frame), now, _no_reply) == b""

    with pytest.raises(ValueError, match="checksum"):
        send("e5fe160000000205", 100)
    with pytest.raises(ValueError, match="selected screen"):
        send(LUMBAR[1], 100)
    with pytest.raises(ValueError, match="unrecognized command"):
        send("e5fe1610000014e2", 100)  # Head massage level 4 with a valid checksum.
    send(THIRD[0], 100)
    with pytest.raises(ValueError, match="before 100 ms"):
        send(THIRD[0], 199)
    send(THIRD[0], 200)
    assert bed.motion == ("combined", "up")
    with pytest.raises(ValueError, match="zero release"):
        send(BACK[1], 300)
    with pytest.raises(ValueError, match="left running"):
        bed.respond("before", "-", b"", 300, _no_reply)
    send(RELEASE, 300)
    assert bed.motion is None
    send(SINGLES["memory_program_1"], 400)
    send(SINGLES["memory_recall_1"], 500)
    assert bed.saved == {"a"} and bed.preset == "a"
    send(RELEASE, 600)
    assert bed.preset is None
    send(SINGLES["lights_on"], 700)
    send(SINGLES["massage_timer_30"], 800)
    send(LEVELS["wave"][3], 900)
    send(OFF[0], 1000)
    send(OFF[1], 1100)
    assert bed.light and bed.timer_minutes == 30  # Last timer word, not an active countdown.
    assert bed.levels == {"wave": 3, "head": 0, "foot": 0}


def test_last_writer_is_selected_across_services_and_ffe4_is_required() -> None:
    example, layout = wire_inputs.case(FOUR)
    route = Route("keeson", example.protocol_variant, "any-label", layout, example.entry_data)
    recipe = build(route)
    assert recipe and isinstance(recipe.bed, OreComfortBed)
    bed = recipe.bed
    with pytest.raises(ValueError, match="last FFE9"):
        bed.respond_gatt("write", FIRST, TX, bytes.fromhex(THIRD[1]), 0, _no_reply)
    with pytest.raises(ValueError, match="on FFE9"):
        bed.respond("write", RX, bytes.fromhex(THIRD[1]), 0, _no_reply)
    bed.respond_gatt("write", LAST, TX, bytes.fromhex(THIRD[1]), 0, _no_reply)
    assert bed.motion == ("waist", "down")
    layout["services"][FIRST].remove(RX)
    assert build(route) is None


def test_okin_bedding3_assigns_the_third_key_to_head_only() -> None:
    scenario, layout = wire_inputs.case("keeson:okin_comfort_bed")
    three = replace(scenario, entry_data={"motor_count": 3}, environment={"motor_count": 3})
    result = asyncio.run(wire_snapshot.capture_scenario(three, layout, family=FAMILY))
    assert result["receiver"] == "model" and "gaps" not in result
    assert result["second"] == {"instant": 1, "commands": {}}
    commands = result["commands"]
    assert not {"cover:both_open", "cover:waist_open", "cover:lumbar_open"} & commands.keys()
    for move, direction, frame in zip(("open", "close"), ("up", "down"), THIRD, strict=True):
        name = "cover:head_" + move
        assert commands[name]["as"] == "head_" + direction
        assert commands["head_" + direction]["writes"] == [
            [0, TX, False, frame, 10, 107],
            [1070, TX, False, RELEASE, 1, 0],
        ]


@pytest.mark.parametrize("sid", CASES)
@pytest.mark.parametrize("instant", (0, 1))
def test_app_commands_and_cleanup(sid: str, instant: int) -> None:
    snapshot = wire_store.load(family=FAMILY)
    case = snapshot["scenarios"][sid]
    wire_store.require_full(case)
    info = case["info"]
    assert info["time_controls"] == []
    app = sid.split(":")[1]
    assert info["setup"]["protocol_variant"] == app
    operations, device, published = wire_contract.timeline(case, snapshot["chars"], instant)
    delta = info["second"] if instant else {}
    commands = {**case["commands"], **delta.get("commands", {})}
    response = sid in ("keeson:americanstar:props_write", FOUR, IPHONE)
    listens = app == "dynasty_bases"
    assert [(op.command, op.characteristic) for op in operations if op.kind == "notify"] == (
        [("connect", RX)] if listens else []
    )
    operations = [op for op in operations if op.kind != "notify"]
    writes: Writes = defaultdict(list)
    for op in operations:
        assert op.kind is response and op.characteristic == TX
        writes[op.command].append((op.at_ms - commands[op.command]["at_ms"], op.payload.hex()))
    expected = FROZEN_FRAMES[app]
    four = sid in (FOUR, IPHONE)
    if not four:
        expected = expected.difference(LUMBAR)
    assert {op.payload.hex() for op in operations} == expected

    assert "connect" not in writes and "read_positions" not in writes
    read = commands["read_positions"]["at_ms"]
    layout = "bedding4 (4M)" if four else "bedding2 (2M)"
    assert [read, 0, "diagnostic", "app_package", APPS[app]] in published
    assert [read, 0, "diagnostic", "layout", layout] in published
    assert all(row[2] in {"diagnostic", "state"} for row in published)
    axes = {"back": BACK, "feet": FEET}
    axes.update({"waist": THIRD, "lumbar": LUMBAR} if four else {"both": THIRD})
    assert {name for name in writes if name.startswith("cover:") and name.endswith("_open")} == {
        f"cover:{key}_open" for key in axes
    }
    for axis, pair in axes.items():
        for move, frame in zip(("open", "close"), pair, strict=True):
            assert writes[f"cover:{axis}_{move}"] == [
                *[(i * 107, frame) for i in range(10)],
                (1070, RELEASE),
            ]
            assert writes[f"stop:{axis}_{move}"] == [
                (0, frame),
                (107, frame),
                (214, frame),
                (421, RELEASE),
                (528, RELEASE),
            ]
        assert writes[f"cover:{axis}_stop"] == [(100, RELEASE)]
    assert writes["stop_all"] == [(100, RELEASE)]
    for end, deadline, release in (("expire", 2000, [2100]), ("stop", 1375, [1475, 1582])):
        name = "lease:" + end
        row = commands[name]
        assert (row["call"]["mode"], row["call"]["duration_ms"], row["call"]["renew_after_ms"]) == (
            "stream",
            1200,
            800,
        )
        active = [(at, BACK[1]) for at in range(0, deadline, 107)]
        assert row["before_release"] == len(active) and row["ended_ms"] == deadline
        assert writes[name] == [*active, *((at, RELEASE) for at in release)]

    _check_accessories(app, commands, writes, published)
    if listens:
        _check_bed_ends_hold(commands["hold:bed_ends"], writes["hold:bed_ends"], device)
        return
    if sid != FOUR:
        assert not device
        return
    # The duplicate UUID must resolve to the later service even after handles change.
    assert delta.get("gatt_services", info["gatt_services"]) == {
        str(i): LAST for i in range(1, len(operations) + 1)
    }
    fault = commands["fault:link_loss"]
    assert fault["error"] == "BedNotConnectedError" and fault["intended"]
    assert fault["elapsed_ms"] == 314
    assert writes["fault:link_loss"] == [(0, LUMBAR[0]), (107, LUMBAR[0])]
    assert device == [
        [fault["at_ms"] + 155, "before:fault:link_loss", "disconnect", "-", "", "link_loss"]
    ]
    assert commands["reconnect:fault:link_loss"]["handles"] == [[258, TX], [259, RX], [261, TX]]
    assert writes["after_reconnect:lumbar_up"] == writes["cover:lumbar_open"]


def _check_bed_ends_hold(command: dict, writes: list[tuple[int, str]], device: list) -> None:
    """Three holds, ended by 0A, 07 and 06 after the third key. The release still follows."""
    timers = (SINGLES[f"massage_timer_{minutes}"] for minutes in (10, 20, 30))
    keys = (BACK[0], BACK[1], FEET[0])
    assert [frame for _at, frame in writes] == [
        frame for timer, key in zip(timers, keys, strict=True) for frame in (timer, *[key] * 3, RELEASE)
    ]
    replies = [row for row in device if row[2] == "notify"]
    assert replies == device and {row[3].split("/")[-1] for row in replies} == {RX}
    ignored = ["000000000000000500", "0000000000000006", "00000000000000060000"]
    assert [row[4] for row in replies] == [
        value for end in ("0a", "07", "06") for value in (*ignored, f"00000000000000{end}00")
    ]
    assert replies[0][0] > command["at_ms"]


def _singles(*frames: str) -> list[tuple[int, str]]:
    return [(100 + 107 * index, frame) for index, frame in enumerate(frames)]


def _check_accessories(app: str, commands: dict, writes: Writes, published: list) -> None:
    for name, frame in SINGLES.items():
        assert writes[name] == [(100, frame)]
    for minutes in (10, 20, 30):
        start = commands[f"massage_timer_{minutes}"]["at_ms"]
        assert [start + 107, 0, "state", "massage_timer", minutes] in published
    for zone, frames in LEVELS.items():
        for level, frame in enumerate(frames):
            name = f"number:ore_comfort_massage_{zone}={level}"
            assert writes[name] == [(100, frame)]
            # Slider preferences are local. They publish before the delayed send.
            assert [
                commands[name]["at_ms"],
                0,
                "state",
                f"ore_comfort_massage_{zone}_level",
                level,
            ] in published
    assert writes["button:ore_comfort_massage_start"] == _singles(
        "e5fe1610000021d5", "e5fe1610000011e5", "e5fe1611000011e4"
    )
    assert writes["massage_off"] == _singles(*OFF)
    restart = "massage:stop_then_start"
    assert commands[restart]["step_starts"] == [[0, 0], [107, 1], [214, 2], [321, 3], [535, 5]]
    assert [commands[restart]["at_ms"] + 535, 0, "state", "massage_timer", None] in published
    if app == "maxcoil_una":
        # Repair 002 START-2 (39/0/25) and START-3 (0/39/1), quantized by the app.
        levels = ("e5fe1610000023d3", "e5fe1610000010e6", "e5fe1611000012e3")
        zero_wave = ("e5fe1610000020d6", "e5fe1610000013e3", "e5fe1611000010e5")
        assert writes["massage:zero_wave"] == _singles(*zero_wave, *zero_wave)
    else:
        levels = ("e5fe1610000023d3", "e5fe1610000012e4", "e5fe1611000011e4")
    assert writes[restart] == _singles(*levels, *OFF, *levels)


def test_replay_catches_a_changed_lumbar_release() -> None:
    snapshot = wire_store.load(family=FAMILY)
    commands = snapshot["scenarios"][FOUR]["commands"]
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire_snapshot.replay(snapshot, [FOUR], require_full=True)) == {}
        commands["after_reconnect:lumbar_up"]["writes"][-1][3] = LUMBAR[1]
        failures = runner.run(wire_snapshot.replay(snapshot, [FOUR], require_full=True))
        assert "command after_reconnect:lumbar_up write 1" in failures[FOUR]
