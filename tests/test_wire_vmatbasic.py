"""VRA 2.4.3 P1 movement, Q1-Q5 reads and the two distinct accessory layouts."""

import json
from pathlib import Path

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.vmatbasic import VMatBasic, build

_BASIC = "vmatbasic"
_CBI = "vmatbasic:cbi"
_XT = "vmatbasic:xtbox"
_MOTOR = "00001526-9f03-0de5-96c5-b8f4f3081186"
_FLOOR = "00001529-9f03-0de5-96c5-b8f4f3081186"
_BOX = "00001550-9f03-0de5-96c5-b8f4f3081186"
_NAME = "00002a00-0000-1000-8000-00805f9b34fb"
_MODEL = "00002a24-0000-1000-8000-00805f9b34fb"
_TEMP = "00001532-9f03-0de5-96c5-b8f4f3081186"
_FW = "00002a26-0000-1000-8000-00805f9b34fb"
_ED = "00001531-9f03-0de5-96c5-b8f4f3081186"
_VECTORS = json.loads((Path(__file__).parent / "fixtures/vmatbasic-vectors.json").read_bytes())
_T = {int(v["id"][1:]): v["expected"] for v in _VECTORS["packets"]}


@pytest.fixture
def snapshot() -> wire_store.Snapshot:
    return wire_store.load(family=_BASIC)


async def test_missing_gap_blocks_discovery_before_io() -> None:
    scenario, layout = wire_inputs.case(_BASIC)
    recipe = build(Route(_BASIC, None, _BASIC, layout, {}))
    assert recipe
    del layout["services"]["00001800-0000-1000-8000-00805f9b34fb"]
    clock = wire_snapshot.FakeClock()
    recorder = wire_snapshot.Recorder(clock)
    client = wire_snapshot.ModelClient(recorder, layout, recipe)
    with wire_snapshot.virtual_time(clock):
        controller = await wire_snapshot._build(scenario, client)
        result = await wire_snapshot._connect(controller, recorder, clock)
    assert result["error"] == "ValueError"
    assert result["detail"] == "V-MAT Basic requires its control, status and GAP services"
    assert not recorder.operations and not recorder.device


def test_only_the_selected_profile_accepts_each_frame() -> None:
    scenario, layout = wire_inputs.case(_CBI)
    route = Route(_BASIC, None, _XT, layout, scenario.entry_data)
    recipe = build(route)
    assert recipe and isinstance(recipe.bed, VMatBasic)
    bed = recipe.bed
    assert bed.profile == "cbi"
    assert build(Route("vibradorm", None, _BASIC, layout, {})) is None
    assert build(Route(_BASIC, None, _BASIC, layout, {"vmatbasic_profile": "other"})) is None
    layout["properties"][_MOTOR] = ["write-without-response"]
    assert build(route) is not None
    layout["properties"][_MOTOR] = ["read"]
    assert build(route) is None

    def silent(*_: object) -> None:
        pytest.fail("V-MAT Basic has no notification channel")

    assert bed.respond("write", _FLOOR, bytes.fromhex("2a0102"), 0, silent) == b""
    assert bed.respond("read", _FLOOR, b"", 7, silent).hex() == "2a0102"
    for receiver, uuid, data in (
        (bed, _BOX, "002c"),
        (bed, _FLOOR, "ff05"),
        (bed, _FLOOR, "ff05a0"),
        (bed, _MOTOR, "000b"),
        (VMatBasic("basic"), _FLOOR, "ff059f"),
        (VMatBasic("xtbox"), _BOX, "001107ff"),
        (VMatBasic("xtbox"), _BOX, "00770804"),
        (VMatBasic("xtbox"), _BOX, "007701000000"),
    ):
        with pytest.raises(ValueError):
            receiver.respond("write", uuid, bytes.fromhex(data), 10, silent)
    bed.respond("write", _MOTOR, b"\x00", 20, silent)
    with pytest.raises(ValueError, match="missing FF"):
        bed.respond("write", _MOTOR, b"\x10", 50, silent)
    with pytest.raises(ValueError, match="without FF"):
        bed.respond("before", "-", b"", 60, silent)
    bed.respond("write", _MOTOR, b"\xff", 70, silent)
    bed.respond("before", "-", b"", 80, silent)
    assert not bed.intended(
        "floor:short", "ValueError", "Floor status requires three bytes", declared=True
    )
    assert not bed.intended(
        "fault:link_loss", "ConnectionError", "V-MAT Basic receiver is not connected", declared=True
    )
    bed.respond("write", _MOTOR, b"\x10", 90, silent)
    bed.respond("disconnect", "-", b"", 100, silent)
    assert bed.respond("read", _FLOOR, b"", 110, silent) == b"\x2a\x01"
    assert not bed.intended("floor:short", "ValueError", "Unknown timer", declared=True)
    assert not bed.intended("fault:link_loss", "ConnectionError", "Other error", declared=True)


def _traffic(
    trace: wire_contract.Timeline, command: str
) -> list[tuple[int, str, str | bool | None, str]]:
    ops = [op for op in trace.operations if op.command == command]
    return [(op.at_ms - ops[0].at_ms, op.characteristic, op.kind, op.payload.hex()) for op in ops]


@pytest.mark.parametrize("sid", [_BASIC, _CBI, _XT])
@pytest.mark.parametrize("instant", [0, 1])
def test_movement_release_rename_and_observed_state(
    snapshot: wire_store.Snapshot, sid: str, instant: int
) -> None:
    case = snapshot["scenarios"][sid]
    wire_store.require_full(case)
    trace = wire_contract.timeline(case, snapshot["chars"], instant)
    commands = case["commands"]
    assert case["info"]["second"] == {"commands": {}, "instant": 1}
    assert commands["connect"]["status"] == "no_writes"
    assert not case["info"]["time_controls"] and not case["info"].get("interrupted_writes")
    assert all(op.kind is True or op.kind == "read" for op in trace.operations)
    for i, key in enumerate(
        ("all_up", "all_down", "back_up", "back_down", "legs_up", "legs_down"), 1
    ):
        assert _traffic(trace, f"hold_{key}") == [
            *((ms, _MOTOR, True, _T[i]) for ms in range(0, 1000, 30)),
            (1000, _MOTOR, True, _T[7]),
        ]
    for key, end, releases in (("lease:expire", 2000, [2000]), ("lease:stop", 1375, [1375, 1382])):
        row = commands[key]
        assert (row["call"]["duration_ms"], row["call"]["renew_after_ms"]) == (1200, 800)
        ticks = range(0, end, 30)
        assert (row["ended_ms"], row["before_release"]) == (end, len(ticks))
        assert _traffic(trace, key) == [
            *((ms, _MOTOR, True, "0b") for ms in ticks),
            *((ms, _MOTOR, True, "ff") for ms in releases),
        ]
    for key, vector, name in (("rename_device", 19, "Bed"), ("rename:utf8", 20, "Béd")):
        assert _traffic(trace, key) == [(0, _NAME, True, _T[vector])]
        assert (commands[key]["at_ms"] + 7, "vmatbasic_device_name", name) in {
            (ms, field, value) for ms, _, _, field, value in trace.published
        }

    # Same-tick reads are distinguishable only by the operation and input ordinals.
    for key in (
        "async_refresh_diagnostics",
        "button:vmatbasic_refresh_info",
        "info:after_reconnect",
    ):
        after_loss = key == "info:after_reconnect"
        if after_loss and sid != _CBI:
            continue
        expected = [
            (_MODEL, "562d4d415420", {"model": "V-MAT "}),
            (
                _TEMP,
                "f0ffffff" if after_loss else "80000000",
                {"temperature": -11.0 if after_loss else 25.0},
            ),
            (
                _FLOOR,
                "000000" if after_loss else "ff059f",
                {
                    "floor_level_observed": 0 if after_loss else 255,
                    "floor_minutes_observed": 0 if after_loss else 1439,
                    "floor_percent_observed": 0.0 if after_loss else 100.0,
                },
            ),
            (_FW, "312e30", {"firmware": "1.0"}),
            (_ED, "02" if after_loss else "03", {"ed": not after_loss}),
        ]
        assert _traffic(trace, key) == [(0, uuid, "read", "") for uuid, _, _ in expected]
        replies = [
            (n, event)
            for n, event in enumerate(trace.device, 1)
            if event[2] == "value" and trace.operations[event[1] - 1].command == key
        ]
        for (n, event), (uuid, payload, state) in zip(replies, expected, strict=True):
            assert event[2:] == ["value", uuid, payload]
            actual = {
                field.removeprefix("vmatbasic_"): value
                for ms, ordinal, kind, field, value in trace.published
                if (ms, ordinal, kind) == (event[0], n, "state")
            }
            assert wire_contract.same_json(actual, state)


@pytest.mark.parametrize("instant", [0, 1])
def test_cbi_toggle_uses_a_fresh_read_and_rebinds_after_loss(
    snapshot: wire_store.Snapshot, instant: int
) -> None:
    case = snapshot["scenarios"][_CBI]
    commands = case["commands"]
    trace = wire_contract.timeline(case, snapshot["chars"], instant)
    for key, level, requested in (
        ("button:vmatbasic_floor_toggle", "ff059f", _T[81]),
        ("floor:off", "ff059f", _T[9]),
        ("floor:on", "000000", _T[8]),
        ("floor:short", "ff05", None),
        ("floor:retry", "ff059f", _T[9]),
    ):
        [event] = [
            e for e in trace.device if e[2] == "value" and trace.operations[e[1] - 1].command == key
        ]
        assert event[3:] == [_FLOOR, level]
        assert _traffic(trace, key) == [(0, _FLOOR, "read", "")] + (
            [(0, _FLOOR, True, requested)] if requested else []
        )
    fault = commands["fault:link_loss"]
    assert fault["intended"] and fault["elapsed_ms"] == 150
    assert _traffic(trace, "fault:link_loss") == [
        (ms, _MOTOR, True, "10") for ms in range(0, 135, 30)
    ]
    assert [
        fault["at_ms"] + 135,
        "before:fault:link_loss",
        "disconnect",
        "-",
        "",
        "link_loss",
    ] in trace.device
    assert commands["reconnect:fault:link_loss"]["call"]["first_handle"] == 257
    assert commands["floor:short"]["intended"] and commands["floor:short"]["error"] == "ValueError"
    assert _traffic(trace, "motion:after_reconnect") == [
        *((ms, _MOTOR, True, "10") for ms in range(0, 100, 30)),
        (100, _MOTOR, True, "ff"),
    ]


@pytest.mark.parametrize("instant", [0, 1])
def test_xt_palette_brightness_settings_and_blind_keys(
    snapshot: wire_store.Snapshot, instant: int
) -> None:
    case = snapshot["scenarios"][_XT]
    trace = wire_contract.timeline(case, snapshot["chars"], instant)
    for key in ("hold_floor_hold", "button:vmatbasic_floor_hold"):
        assert _traffic(trace, key) == [(ms, _BOX, True, _T[82]) for ms in range(0, 1000, 30)]
    singles = {
        "floor:15_min": 10,
        # T011 tests the builder clamp. The UI reaches the same bytes with 6/255.
        "number:vmatbasic_floor_minutes=255": 11,
        "number:vmatbasic_mood_brightness=0": 12,
        "number:vmatbasic_mood_brightness=100": 13,
        "number:vmatbasic_mood_speed=0": 17,
        "number:vmatbasic_mood_speed=255": 18,
        "button:vmatbasic_mood_toggle": 83,
        "button:vmatbasic_mood_nightlight": 84,
        "button:vmatbasic_massage_back": 88,
        "button:vmatbasic_massage_legs": 89,
        "button:vmatbasic_massage_off": 90,
    }
    for i in range(1, 4):
        singles[f"select:vmatbasic_mood_effect=e{i}"] = 84 + i
        singles[f"button:vmatbasic_massage_program_{i}"] = 90 + i
    for i in range(1, 21):
        singles[f"select:vmatbasic_mood_palette=col{i}"] = 18 + 3 * i
        singles[f"mood:half:col{i}" if i < 20 else "mood:half"] = 19 + 3 * i
    for key, vector in singles.items():
        assert _traffic(trace, key) == [(0, _BOX, True, _T[vector])]
    for key, field, value in (
        ("floor:15_min", "floor_minutes_requested", 15),
        ("mood:half", "mood_brightness", 50),
        ("mood:half:col1", "mood_palette", "col1"),
        ("number:vmatbasic_mood_speed=255", "mood_speed", 255),
    ):
        at = case["commands"][key]["at_ms"] + 7
        assert any(
            ms == at and name == f"vmatbasic_{field}" and actual == value
            for ms, _, _, name, actual in trace.published
        )
    assert not any(
        "massage" in field or "mood_power" in field for _, _, _, field, _ in trace.published
    )


async def test_replay_detects_a_stale_floor_level(snapshot: wire_store.Snapshot) -> None:
    assert await wire_snapshot.replay(snapshot, [_CBI], require_full=True) == {}
    case = snapshot["scenarios"][_CBI]
    trace = wire_contract.timeline(case, snapshot["chars"], 0)
    [event] = [
        e
        for e in case["info"]["device"]
        if e[2] == "value" and trace.operations[e[1] - 1].command == "floor:on"
    ]
    assert event[4] == "000000"
    event[4] = "ff059f"
    failures = await wire_snapshot.replay(snapshot, [_CBI], require_full=True)
    assert failures[_CBI].startswith("command floor:on write 1")
