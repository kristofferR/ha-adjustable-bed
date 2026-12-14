"""CST P1 command tables and Nectar Move 003 parser vectors, independent of the codec."""

import asyncio
from collections import defaultdict
from typing import NamedTuple
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_store
from scripts import wire_snapshot as wire
from scripts.wire_beds import Route
from scripts.wire_beds.okin_cst import Cst, build
from tests.okin_nframe_vectors import FROZEN_FRAMES

TX = "62741525-52f9-8864-b1ab-3b3a8d65950b"
RX = "62741625-52f9-8864-b1ab-3b3a8d65950b"
STOP = "0c02000000000000000000000000"
HEAD = ("0c02000000010000000000000000", "0c02000000020000000000000000")
FEET = ("0c02000000040000000000000000", "0c02000000080000000000000000")
LUMBAR = ("0c02000000100000000000000000", "0c02000000200000000000000000")
ZG = ("0c02000010000000000000000000", "0c02080010000000000000000000")
TV = ("0c02000040000000000000000000", "0c02080040000000000000000000")
LOUNGE = ("0c02000020000000000000000000", "0c02080020000000000000000000")
MEMORY = ("0c02000100000000000000000000", "0c02080100000000000000000000")
TIMER = "0c02000002000000000000000000"
WAVE_1 = "0c02000000000008000000000000"
WAVE_2 = "0c02000000000010000000000000"
WAVE_3 = "0c02000000000020000000000000"


class App(NamedTuple):
    motors: tuple[str, ...]
    style: str
    slots: tuple[tuple[str, str], ...]
    live_frames: int


TWO = ("head", "feet")
THREE = (*TWO, "lumbar")
APPS = {
    "cst_mf900": App(THREE, "global", (ZG, TV, LOUNGE), 24),
    "cst_resident": App(TWO, "zoned", (ZG, TV, LOUNGE, MEMORY), 24),
    "cst_aviada": App(THREE, "global", (ZG, TV, LOUNGE), 24),
    "cst_bob": App(TWO, "zoned", (ZG, LOUNGE), 25),
    "cst_carefree": App(TWO, "none", (ZG,), 12),
    "cst_clarity": App(TWO, "global", (ZG, TV, LOUNGE), 22),
    "cst_contempo": App(THREE, "global", (ZG, TV, LOUNGE), 24),
    "cst_nectar_move": App(TWO, "increase_only", (ZG, LOUNGE), 13),
    "cst_sanctuary": App(TWO, "zoned", (ZG, LOUNGE), 23),
    "cst_support": App(THREE, "zoned", (ZG, TV, LOUNGE), 26),
}

# Existing direct method probes outside the individual app's live command table.
LUMBAR_PROBES = {"lumbar_up", "lumbar_down"}
INTENSITY = {"massage_intensity_up", "massage_intensity_down"}
LIGHTS = {"lights_on", "lights_off"}
PROBES = {
    "cst_resident": LUMBAR_PROBES | LIGHTS | INTENSITY | {"lights_toggle"},
    "cst_bob": LUMBAR_PROBES | {"preset_incline"},
    "cst_carefree": LUMBAR_PROBES
    | INTENSITY
    | {"preset_incline", "preset_lounge", "preset_reading", "massage_off"},
    "cst_clarity": LUMBAR_PROBES,
    "cst_nectar_move": LUMBAR_PROBES
    | LIGHTS
    | {"preset_incline", "massage_off", "massage_intensity_down", "massage_mode_step"},
    "cst_sanctuary": LUMBAR_PROBES | INTENSITY | {"preset_incline"},
    "cst_support": INTENSITY,
}


def _buttons(profile: str, app: App) -> dict[str, str]:
    keys = {
        "preset_zero_g": ZG[0],
        "preset_incline": TV[0],
        "preset_lounge": LOUNGE[0],
        "preset_reading": LOUNGE[0],
        "preset_flat": "0c02080000000000000000000000",
        "preset_anti_snore": "0c02000080000000000000000000",
        "lights_on": "0c02000000000000004000000000",
        "lights_off": "0c02000000000000008000000000",
        "lights_toggle": "0c02000200000000000000000000",
        "massage_intensity_up": "0c0200000c000000000000000000",
        "massage_intensity_down": "0c02018000000000000000000000",
        "massage_off": "0c02020000000000000000000000",
        "after_reconnect:save": ZG[1],
    }
    for slot, (recall, save) in enumerate(app.slots, 1):
        keys[f"memory_recall_{slot}"] = recall
        keys[f"memory_program_{slot}"] = save
    if app.style == "zoned":
        keys["massage_head_up"] = "0c02000008000000000000000000"
        keys["massage_foot_up"] = "0c02000004000000000000000000"
        keys["massage_head_down"] = "0c02008000000000000000000000"
        keys["massage_foot_down"] = "0c02010000000000000000000000"
        if profile in {"cst_bob", "cst_support"}:
            keys["massage_head_down"] = "0c02008000000080000000000000"
            keys["massage_foot_down"] = (
                "0c02010000000100000000000000"
                if profile == "cst_bob"
                else "0c02000000000100000000000000"
            )
        if profile in {"cst_bob", "cst_sanctuary"}:
            keys["massage_toggle"] = "0c02000000000000010000000000"
    if profile == "cst_resident":
        keys.update(
            {
                "massage_wave_next": WAVE_1,
                "massage_wave_previous": WAVE_3,
                "wave:2": WAVE_2,
                "massage_mode_step": TIMER,
                "timer:second": TIMER,
                "timer:third": TIMER,
            }
        )
    elif profile != "cst_carefree":
        keys["massage_mode_step"] = WAVE_1
        if profile != "cst_nectar_move":
            keys.update({"wave:2": WAVE_2, "wave:3": WAVE_3})
    return keys


def _press(frame: str, pulses: int, release: int, stops: int = 2) -> list[tuple[int, str]]:
    # 100 ms repeat delay plus 7 ms synthetic write latency.
    return [(107 * i, frame) for i in range(pulses)] + [
        (release + 107 * i, STOP) for i in range(stops)
    ]


def _expected_writes(profile: str, app: App, commands: dict) -> dict[str, list[tuple[int, str]]]:
    nectar = profile == "cst_nectar_move"
    # The direct STOP helper follows cleanup with stop_all. Nectar deduplicates the pair.
    stops = 2 if nectar else 4
    repeats = 1 if nectar else 6
    writes = {
        name: _press(frame, repeats, repeats * 107)
        for name, frame in _buttons(profile, app).items()
    }
    writes["stop_all"] = [(100, STOP), (207, STOP)]
    for motor, (up, down) in {
        "head": HEAD,
        "back": HEAD,
        "legs": FEET,
        "feet": FEET,
        "lumbar": LUMBAR,
    }.items():
        writes[f"{motor}_up"] = _press(up, 10, 1070)
        writes[f"{motor}_down"] = _press(down, 10, 1070)
        writes[f"{motor}_stop"] = writes["stop_all"]
        if motor in app.motors:
            writes[f"cover:{motor}_stop"] = writes["stop_all"]
            for action, frame in (("open", up), ("close", down)):
                writes[f"cover:{motor}_{action}"] = _press(frame, 10, 1070)
                writes[f"stop:{motor}_{action}"] = _press(frame, 3, 421, stops)
    for end, elapsed, count, releases in (("expire", 2000, 19, 2), ("stop", 1375, 13, stops)):
        row = commands[f"lease:{end}"]
        assert row["ended_ms"] == elapsed and row["before_release"] == count
        assert row["call"] == {
            "lease": end,
            "action": "down",
            "resource": "motor:*" if nectar else "motor:head",
            "move": {"entity": "cover", "key": "head", "action": "close"},
            "pulse_lease": True,
            "mode": "stream",
            "duration_ms": 1200,
            "renew_after_ms": 800,
            "end_after_ms": elapsed,
            "ceiling_ms": 30000,
            "expect": "write",
        }
        writes[f"lease:{end}"] = _press(HEAD[1], count, elapsed + 100, releases)
    writes["fault:link_loss"] = [(0, HEAD[0])]
    writes["after_reconnect:head_up"] = writes["head_up"]
    return writes


FAULT = "fault:link_loss"
RECONNECT = "reconnect:fault:link_loss"
DETAIL = "The bed is not connected. Check that it is powered on and in range, then try again."


def _check_feedback(profile: str, app: App, commands: dict, trace: wire_contract.Timeline) -> None:
    def start(name: str) -> int:
        return commands[name]["at_ms"]

    first = {}
    for ordinal, op in enumerate(trace.operations, 1):
        first.setdefault(op.command, ordinal)

    def reply(name: str, data: str, subscription: int = 0) -> list:
        return [start(name) + 7, first[name], "notify", RX, data, subscription]

    short = "00" * 10
    signed = short + "ff"
    nectar = profile == "cst_nectar_move"
    saves = [(signed,), (short + "00",)] * 2
    if profile in {"cst_carefree", "cst_clarity"}:
        saves = [("000000000000a000000001",)] * len(app.slots)
    elif profile == "cst_mf900":
        saves = [(short, short + "09"), (signed,), (short + "09",)]
    elif nectar:
        # PV3 (short) and PV2 (unchanged) leave the save pending until byte 10 changes.
        saves = [(short, signed), (signed, short + "00")]
    device = []
    for slot in range(1, len(app.slots) + 1):
        device.extend(reply(f"memory_program_{slot}", data) for data in saves[slot - 1])
    if profile == "cst_resident":
        for name, code in (
            ("massage_mode_step", "01"),
            ("timer:second", "02"),
            ("timer:third", "03"),
        ):
            device.append(reply(name, short + code))
    device.append([start(FAULT) + 50, "before:fault:link_loss", "disconnect", "-", "", "link_loss"])
    save = "after_reconnect:save"
    before_save = len(device)
    device.extend(reply(save, data, 1) for data in saves[0])
    assert trace.device == device

    # The other apps consume no save or timer state in HA.
    published = [
        [1184, 0, "diagnostic", "cst_profile", profile],
        [1184, 0, "diagnostic", "cst_motors", list(app.motors)],
        [1184, 0, "diagnostic", "cst_massage_style", app.style],
    ]
    if nectar:

        def state(at: int, consumed: int, value: bool) -> list:
            return [at, consumed, "state", "memory_save_response_observed", value]

        published = [
            state(0, 0, False),
            state(0, 0, False),
            *published,
            state(start("memory_program_1"), 0, False),
            state(start("memory_program_1") + 7, 2, True),
            state(start("memory_program_2"), 2, False),
            state(start("memory_program_2") + 7, 4, True),
            state(start(FAULT) + 50, 5, False),
            state(start(RECONNECT), 5, False),
            state(start(RECONNECT), 5, False),
            [start(save), 5, "diagnostic", "cst_profile", profile],
            state(start(save), 5, False),
            state(start(save) + 7, 7, True),
        ]
    else:
        published.append([start(save), before_save, "diagnostic", "cst_profile", profile])
    assert wire_contract.same_json(trace.published, published)


@pytest.mark.parametrize("variant", [None, *APPS])
@pytest.mark.parametrize("instant", [0, 1])
def test_cst_wire(variant: str | None, instant: int) -> None:
    snapshot = wire_store.load(family="okin_cst")
    sid = f"okin_cst:{variant}" if variant else "okin_cst"
    case = snapshot["scenarios"][sid]
    wire_store.require_full(case)
    profile = variant or "cst_mf900"
    app = APPS[profile]
    info = case["info"]
    assert info["receiver"] == "model"
    assert info["setup"]["protocol_variant"] == variant
    assert info["setup"]["pair_primary"] is None
    assert info["setup"]["gatt"] == {
        "services": [["62741523-52f9-8864-b1ab-3b3a8d65950b", [TX, RX]]],
        "properties": {TX: ["write"], RX: ["notify"]},
        "descriptors": {RX: ["00002902-0000-1000-8000-00805f9b34fb"]},
    }
    assert info["time_controls"] == []
    overlay = info["second"] if instant else {}
    assert not overlay.get("interrupted_writes", info.get("interrupted_writes"))
    commands = case["commands"] | overlay.get("commands", {})
    trace = wire_contract.timeline(case, snapshot["chars"], instant)
    subscriptions = []
    actual = defaultdict(list)
    for op in trace.operations:
        if op.kind == "notify":
            subscriptions.append(op)
        else:
            assert op.kind is True and op.characteristic == TX
            actual[op.command].append((op.at_ms - commands[op.command]["at_ms"], op.payload.hex()))

    fault = commands[FAULT]
    assert {name for name, row in commands.items() if row.get("ok", row["status"]) != "ok"} == {
        FAULT
    }
    assert fault["status"] == "error" and fault["error"] == "BedNotConnectedError"
    assert fault["detail"] == DETAIL and fault["intended"] and fault["elapsed_ms"] == 207
    reconnect = commands[RECONNECT]
    assert reconnect["at_ms"] == fault["at_ms"] + 207
    assert reconnect["handles"] == [[258, TX], [259, RX]]
    assert subscriptions == [
        wire_contract.Operation(0, "connect", RX, "notify", b""),
        wire_contract.Operation(reconnect["at_ms"], RECONNECT, RX, "notify", b""),
    ]
    assert commands["after_reconnect:head_up"]["at_ms"] == reconnect["at_ms"]
    assert commands["after_reconnect:save"]["at_ms"] == reconnect["at_ms"] + 1184
    expected = _expected_writes(profile, app, commands)
    assert set(commands) == {*expected, "connect", RECONNECT}
    assert actual.keys() == expected.keys()
    for name, writes in expected.items():
        assert actual[name] == writes, name

    probes = PROBES.get(profile, set())
    assert all("expect" not in commands[name]["call"] for name in probes)
    sent = {frame for name in actual.keys() - probes for _, frame in actual[name]}
    assert sent <= FROZEN_FRAMES[profile]
    assert len(sent) == app.live_frames
    _check_feedback(profile, app, commands, trace)


def test_selector_and_gatt_roles_do_not_follow_the_scenario_label() -> None:
    layout = wire_inputs.load_inputs("okin_cst").layouts["okin_cst"]

    def selected(variant: str) -> str | None:
        recipe = build(Route("okin_cst", variant, "okin_cst:cst_bob", layout, {}))
        if recipe is None:
            return None
        assert isinstance(recipe.bed, Cst)
        return recipe.bed.profile

    assert selected("auto") == "cst_mf900"
    assert selected("cst_resident") == "cst_resident"
    assert selected("cst_unknown") is None
    layout["properties"][TX] = ["write-without-response"]
    assert selected("cst_resident") is None
    layout["properties"][TX] = ["write"]
    layout["descriptors"].clear()
    assert selected("cst_mf900") is None


def test_resident_requires_subscription_correct_words_and_release() -> None:
    bed = Cst("cst_resident")
    notify = Mock()

    def write(frame: str) -> None:
        bed.respond("write", TX, bytes.fromhex(frame), 0, notify)

    with pytest.raises(ValueError, match="subscription"):
        write(TIMER)
    bed.respond("subscribe", RX, b"", 0, notify)
    for frame in (TIMER[:-2], "0c03" + TIMER[4:], TIMER[:-2] + "01"):
        with pytest.raises(ValueError, match="invalid CST frame"):
            write(frame)
    for frame in ("0c02000000050000000000000000", "0c02000000000100000000000000"):
        with pytest.raises(ValueError, match="unexpected cst_resident"):
            write(frame)
    write(TIMER)
    write(TIMER)
    notify.assert_called_once_with(RX, bytes(10) + b"\x01")
    with pytest.raises(ValueError, match="command change"):
        write(HEAD[0])
    write(STOP)
    with pytest.raises(ValueError, match="STOP pair"):
        bed.respond("before", "-", b"", 0, notify)
    write(STOP)
    bed.respond("before", "-", b"", 0, notify)
    write(HEAD[0])
    error = "BedNotConnectedError"
    assert bed.intended(FAULT, error, DETAIL, declared=True) is None
    bed.respond("disconnect", "-", b"", 50, notify)
    assert bed.intended(FAULT, error, DETAIL, declared=True)
    assert bed.intended(FAULT, error, DETAIL, declared=False) is None
    assert bed.intended(FAULT, "TimeoutError", DETAIL, declared=True) is None
    assert bed.intended(FAULT, error, "different failure", declared=True) is None
    assert bed.intended("head_up", error, DETAIL, declared=True) is None
    with pytest.raises(ValueError, match="subscription"):
        write(HEAD[0])
    bed.respond("subscribe", RX, b"", 0, notify)
    write(HEAD[0])
    write(HEAD[0])
    bed.respond("disconnect", "-", b"", 150, notify)
    assert bed.intended(FAULT, error, DETAIL, declared=True) is None


def test_replay_detects_stale_save_wrong_zone_and_missing_release() -> None:
    reference = wire_store.load(family="okin_cst")
    nectar = "okin_cst:cst_nectar_move"
    resident = "okin_cst:cst_resident"
    mfirm = "okin_cst:cst_mf900"
    with asyncio.Runner(debug=False) as runner:
        assert (
            runner.run(wire.replay(reference, [nectar, resident, mfirm], require_full=True)) == {}
        )
        # Replace the change with the preceding valid but unchanged Nectar PV2.
        replies = reference["scenarios"][nectar]["info"]["device"]
        replies[3][4] = replies[2][4]
        zone = reference["scenarios"][resident]["commands"]["massage_foot_down"]["writes"][0]
        zone[3] = "0c02000000000100000000000000"  # Support only
        release = reference["scenarios"][mfirm]["commands"]["lease:stop"]["writes"][-1]
        release[3] = HEAD[1]
        failures = runner.run(wire.replay(reference, [nectar, resident, mfirm], require_full=True))
    assert "published" in failures[nectar]
    assert "command massage_foot_down write" in failures[resident]
    assert "command lease:stop write" in failures[mfirm]
