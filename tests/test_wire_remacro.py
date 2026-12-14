"""SynData app counters, independent release vectors and split screen selection."""

from collections import defaultdict
from dataclasses import replace
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.remacro import Remacro, build

_SERVICE = "6e403587-b5a3-f393-e0a9-e50e24dcca9e"
_WRITE = "6e403588-b5a3-f393-e0a9-e50e24dcca9e"
_NOTIFY = "6e403589-b5a3-f393-e0a9-e50e24dcca9e"
_SPLIT = "remacro:jeromes:52"
_LINK_ERROR = "The bed is not connected. Check that it is powered on and in range, then try again."


def test_split_screen_rejects_cross_side_release_and_stale_serial() -> None:
    scenario, layout = wire_inputs.case(_SPLIT)
    route = Route("remacro", "jeromes", "any label", layout, scenario.entry_data)
    recipe = build(route)
    assert recipe and isinstance(recipe.bed, Remacro)
    assert build(replace(route, layout={"services": {_SERVICE: [_WRITE]}})) is None
    assert build(replace(route, entry_data={"remacro_model": 53})) is None
    assert build(replace(route, variant="unknown")) is None
    bed, notify = recipe.bed, Mock()

    def write(frame: str) -> None:
        bed.respond("write", _WRITE, bytes.fromhex(frame), 0, notify)

    with pytest.raises(ValueError, match="subscription"):
        write("0201046400000000")
    bed.respond("subscribe", _NOTIFY, b"", 0, notify)
    with pytest.raises(ValueError, match="3588"):
        bed.respond("write", _NOTIFY, bytes(8), 0, notify)
    for frame in ("02010101", "0203010100000000"):
        with pytest.raises(ValueError, match="SynData control"):
            write(frame)
    for frame in ("0201010100000000", "0201010000000000"):
        with pytest.raises(ValueError, match="screen key"):
            write(frame)  # FourActivity head and global STOP are absent in NineActivity.
    with pytest.raises(ValueError, match="white level"):
        write("0101010580ffffff")  # No LED slider in Jerome's.
    write("0201046400000000")  # T062, right head up
    with pytest.raises(ValueError, match="wrong Remacro motor release"):
        write("0301006400000000")  # T058 stops the left head.
    with pytest.raises(ValueError, match="missing Remacro motor release"):
        bed.respond("before", "-", b"", 1000, notify)
    write("0301036400000000")
    with pytest.raises(ValueError, match="serial"):
        write("0401036400000000")
    write("0301036400000000")  # Repeated hold key retains its serial.
    assert notify.call_count == 2  # No command ACK.
    assert not bed.intended("fault:link_loss", "BedNotConnectedError", _LINK_ERROR, declared=True)
    write("0401046400000000")
    bed.respond("disconnect", "-", b"", 2000, notify)
    assert bed.intended("fault:link_loss", "BedNotConnectedError", _LINK_ERROR, declared=True)
    assert not bed.intended("fault:link_loss", "ConnectionError", _LINK_ERROR, declared=True)
    assert not bed.intended("head_up", "BedNotConnectedError", _LINK_ERROR, declared=True)
    assert not bed.intended("fault:link_loss", "BedNotConnectedError", "changed", declared=True)


def test_rgb2_taps_preview_and_save_the_current_white_level() -> None:
    bed, notify = Remacro(jeromes=False, split=False), Mock()
    bed.respond("subscribe", _NOTIFY, b"", 0, notify)
    # TV055 / V-W001 and TV056 / V-W002, with consecutive tap serials.
    bed.respond("write", _WRITE, bytes.fromhex("0101010580ffffff"), 150, notify)
    with pytest.raises(ValueError, match="stale"):
        bed.respond("write", _WRITE, bytes.fromhex("02010f05ffffffff"), 650, notify)
    bed.respond("write", _WRITE, bytes.fromhex("02010f0580ffffff"), 650, notify)
    with pytest.raises(ValueError, match="white level"):
        bed.respond("write", _WRITE, bytes.fromhex("0301010580fffffe"), 800, notify)
    detail = "CS-B300M has memory slots 1-2"
    assert bed.intended("memory:recall_3", "ValueError", detail, declared=True)
    assert not bed.intended("memory_recall_2", "ValueError", detail, declared=True)
    assert not bed.intended(
        "memory:recall_3", "ValueError", "CS-B500YM has memory slots 1-2", declared=True
    )
    assert not bed.intended("memory:recall_3", "TypeError", detail, declared=True)


def _capture(
    sid: str, instant: int
) -> tuple[dict, wire_contract.Timeline, dict[str, list[tuple[int, str]]]]:
    data = wire_store.load(family="remacro")
    case = data["scenarios"][sid]
    info, commands = case["info"], case["commands"]
    assert info["receiver"] == "model" and info["time_controls"] == []
    assert not info.get("gaps") and not info.get("interrupted_writes")
    assert info["setup"]["gatt"]["services"] == [[_SERVICE, [_WRITE, _NOTIFY]]]
    run = wire_contract.timeline(case, data["chars"], instant)
    writes: dict[str, list[tuple[int, str]]] = defaultdict(list)
    for op in run.operations:
        if op.kind == "notify":
            assert op.characteristic == _NOTIFY and op.command in (
                "connect",
                "reconnect:fault:link_loss",
            )
        else:
            assert op.kind is False and op.characteristic == _WRITE
        writes[op.command].append((op.at_ms - commands[op.command]["at_ms"], op.payload.hex()))
    assert writes["connect"] == [(0, "")]
    assert run.device[:2] == [
        [0, 1, "notify", _NOTIFY, "018700000000000000", 0],
        [0, 1, "notify", _NOTIFY, "028800000000000000", 0],
    ]
    if sid != _SPLIT:
        assert len(run.device) == 2
    return commands, run, writes


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("sid", ["remacro", "remacro:the_brick", "remacro:jeromes", _SPLIT])
def test_screen_controls_and_latched_releases(sid: str, instant: int) -> None:
    commands, run, writes = _capture(sid, instant)
    split = sid == _SPLIT
    jeromes = sid in ("remacro:jeromes", _SPLIT)

    # The app vectors use a sample serial. Check it independently at the counter
    # boundaries and compare the other seven bytes on every motor invocation.
    def body(name: str) -> list[tuple[int, str]]:
        return [(at, frame[2:]) for at, frame in writes[name]]

    def key(code: str) -> str:
        return "01" + code + "00000000"

    axes = (
        ("back", ("head", "back"), ("0164", "0264", "0064") if split else ("0101", "0201", "0001")),
        ("legs", ("feet", "legs"), ("0d64", "0e64", "0c64") if split else ("0501", "0601", "0401")),
        ("lumbar", ("lumbar",), ("0764", "0864", "0664") if split else ("0901", "0a01", "0801")),
        ("all_motors", (), ("4464", "4564", "4364") if split else ("1001", "1101", "0100")),
    )
    for axis, aliases, (up, down, stop) in axes:
        assert body(f"cover:{axis}_stop") == [(0, key(stop))]
        for direction, action, code in (("up", "open", up), ("down", "close", down)):
            move = [(0, key(code)), (1127, key(stop))]
            assert body(f"cover:{axis}_{action}") == move
            for motor in aliases:
                assert body(f"{motor}_{direction}") == move
                assert body(f"{motor}_stop") == [(0, key(stop))]
            interrupted = [(0, key(code)), (420, key(stop))]
            if not split:
                interrupted.append((427, key("0100")))
            assert body(f"stop:{axis}_{action}") == interrupted
    assert writes["head_up"][0] == (0, "0201016400000000" if split else "0201010100000000")
    assert writes["head_stop"][0][1][:2] == ("05" if jeromes else "06")
    assert body("stop_all") == ([] if split else [(0, key("0100"))])
    for end, deadline in (("expire", 2000), ("stop", 1375)):
        name = f"lease:{end}"
        row = commands[name]
        assert row["call"]["mode"] == "latched" and row["call"]["ceiling_ms"] == 10_000
        assert row["call"]["duration_ms"] == 1200 and row["call"]["renew_after_ms"] == 800
        assert row["before_release"] == 1 and row["ended_ms"] == deadline
        # NineActivity's local select is already on the right. No global STOP.
        expected = [
            (0, key("0564" if split else "0201")),
            (deadline + 120, key("0364" if split else "0001")),
        ]
        if end == "stop" and not split:
            expected.append((deadline + 127, key("0100")))
        assert body(name) == expected

    for name, code in {
        "preset_flat": "1101",
        "memory_recall_1": "3065" if split else "1103",
        "memory_program_1": "4065" if split else "1003",
        "memory_recall_2": "3165" if split else "1303",
        "memory_program_2": "4165" if split else "1203",
        "lights_on": "0105",
        "lights_off": "0005",
        "massage_foot_toggle": "0402",
        "massage_head_toggle": "0102",
        "massage_mode_step": "3002",
        "wave:head_2": "0124" if split else "2102",  # T057 is literally 0x2401.
        "wave:head_3": "4202" if split else "2202",
        "wave:head_wrap": "3301" if split else "2301" if jeromes else "2002",
    }.items():
        assert body(name) == [(0, key(code))]
    rejected = commands["memory:recall_3"]
    assert rejected["intended"] and rejected["error"] == "ValueError" and rejected["writes"] == []
    assert {name for name, row in commands.items() if row.get("intended")} == (
        {"memory:recall_3", "fault:link_loss"} if split else {"memory:recall_3"}
    )
    if jeromes:
        assert "button:remacro_led_brightness_save" not in commands
        if not split:
            assert run.published == []
        return
    assert writes["button:remacro_led_brightness_save"] == [(500, "51010f05ffffffff")]
    assert writes["number:remacro_led_brightness=0"] == [(150, "5201010500ffffff")]
    assert writes["number:remacro_led_brightness=255"] == [(150, "53010105ffffffff")]
    assert writes["level:preview"] == [(150, "5c01010580ffffff")]
    assert writes["level:save"] == [(500, "5d010f0580ffffff")]
    level = "remacro_led_brightness"
    assert run.published == [
        [0, 0, "state", level, 255],
        [commands[f"number:{level}=0"]["at_ms"], 2, "state", level, 0],
        [commands[f"number:{level}=255"]["at_ms"], 2, "state", level, 255],
        [commands["level:preview"]["at_ms"], 2, "state", level, 128],
    ]


@pytest.mark.parametrize("instant", [0, 1])
def test_jeromes_split_side_serial_and_subscription_survive_link_loss(instant: int) -> None:
    commands, run, writes = _capture(_SPLIT, instant)
    side = "remacro_control_side"
    for option in ("left", "right"):
        assert commands[f"select:{side}={option}"]["status"] == "no_writes"
    assert writes["right:all"] == [(0, "4801566400000000"), (1127, "4901556400000000")]
    assert writes["right:lumbar"] == [(0, "4a010a6400000000"), (1127, "4b01096400000000")]
    assert writes["right:feet"] == [(0, "4c010d6400000000"), (1127, "4d010c6400000000")]
    assert writes["right:memory_2"] == [(0, "4601496500000000")]
    lost, reconnect = commands["fault:link_loss"], commands["reconnect:fault:link_loss"]
    assert lost["elapsed_ms"] == 1127 and lost["detail"] == _LINK_ERROR
    assert writes["fault:link_loss"] == [(0, "4e01046400000000")]
    assert reconnect["handles"] == [[258, _WRITE], [259, _NOTIFY]]
    assert writes["reconnect:fault:link_loss"] == [(0, "")]
    rebound = reconnect["at_ms"]
    assert rebound == lost["at_ms"] + 1127
    trigger = next(
        i for i, op in enumerate(run.operations, 1) if op.command == "reconnect:fault:link_loss"
    )
    assert run.device[2:] == [
        [lost["at_ms"] + 300, "before:fault:link_loss", "disconnect", "-", "", "link_loss"],
        [rebound, trigger, "notify", _NOTIFY, "018700000000000000", 1],
        [rebound, trigger, "notify", _NOTIFY, "028800000000000000", 1],
    ]
    assert run.published == [
        [0, 0, "state", side, "left"],
        [commands[f"select:{side}=left"]["at_ms"], 2, "state", side, "left"],
        [commands[f"select:{side}=right"]["at_ms"], 2, "state", side, "right"],
        [rebound, 3, "state", side, "right"],
    ]
    # The lost STOP used 4f. The fresh link must retain both side and counter.
    assert writes["after_reconnect:head"] == [(0, "5001056400000000"), (1127, "5101036400000000")]
    assert writes["after_reconnect:memory_2"] == [(0, "5101396500000000")]


async def test_replay_detects_a_valid_release_for_the_wrong_side() -> None:
    data = wire_store.load(family="remacro")
    assert await wire_snapshot.replay(data, [_SPLIT], require_full=True) == {}
    release = data["scenarios"][_SPLIT]["commands"]["lease:expire"]["writes"][-1]
    release[3] = "4101006400000000"  # Same serial, left instead of right.
    failures = await wire_snapshot.replay(data, [_SPLIT], require_full=True)
    assert "lease:expire" in failures[_SPLIT]
