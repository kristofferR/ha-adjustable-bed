"""TEMPUR AU 1.6 command table, timer vectors and corrected schedule dispatch."""

from collections import defaultdict
from dataclasses import replace
from datetime import datetime
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.tempur_au import TempurAU, build

_APP = "tempur_au"
_D1 = "tempur_au:D1"
_TX = "0000ffe9-0000-1000-8000-00805f9b34fb"
_RX = "0000ffe4-0000-1000-8000-00805f9b34fb"
_LAST_RX = "0000fff3-0000-1000-8000-00805f9b34fb"
_LAST = "0000fff4-0000-1000-8000-00805f9b34fb"
_ZERO = "e5fe160000000006"
_UP = "e5fe160100000005"
_DOWN = "e5fe160200000004"
_TIMER = "e5fe160002000004"
_DISMISS = "e180049a"
_WEEKLY = "ed8003071eff03000000000000000068"
_FULL = "ed80030600ff03070fff00081eff034a"
_LIMIT = "Each alarm table supports at most 3 enabled records"
_TWENTY = "00" * 14 + "0200"
_FILTERED = "00" * 13 + "200200"
_FILTERED_19 = "00" * 14 + "2003000000"


def test_clock_gate_pulse_and_dismissal_are_connection_scoped() -> None:
    scenario, layout = wire_inputs.case(_D1)
    route = Route(_APP, None, "arbitrary", layout, scenario.entry_data)
    assert build(replace(route, entry_data={"product_type": "unknown"})) is None
    assert build(replace(route, variant="classic")) is None
    recipe = build(route)
    assert recipe and isinstance(recipe.bed, TempurAU)
    bed = recipe.bed
    notify = Mock()
    clock = "e780017e091a0c223890"

    def write(frame: str, at: int = 2007) -> None:
        bed.respond("write", _TX, bytes.fromhex(frame), at, notify)

    with pytest.raises(ValueError, match="subscription"):
        write(clock)
    bed.respond("subscribe", _RX, b"", 0, notify)
    with pytest.raises(ValueError, match="last matching"):
        bed.respond_gatt(
            "write", next(iter(layout["services"])), _TX, bytes.fromhex(clock), 2007, notify
        )
    with pytest.raises(ValueError, match="too early"):
        write(clock, 1999)
    with pytest.raises(ValueError, match="clock initialization"):
        write(_UP)
    write(clock)
    assert bed.clock == datetime(2026, 10, 26, 12, 34, 56)
    with pytest.raises(ValueError, match="checksum"):
        write("e5fe160100000004")
    for other_screen in ("e5fe1600000800fe", "e5fe160000010005"):
        with pytest.raises(ValueError, match="layout"):
            write(other_screen)
    write(_TIMER)
    with pytest.raises(ValueError, match="pulse repeated"):
        write(_TIMER)
    with pytest.raises(ValueError, match="before release"):
        write(_UP)
    write(_ZERO)
    write(_DISMISS)
    with pytest.raises(ValueError, match="second dismissal"):
        write(_UP)
    write(_DISMISS)
    bed.respond("before", "-", b"", 3000, notify)
    bed.respond("disconnect", "-", b"", 3100, notify)
    bed.respond("subscribe", _RX, b"", 3500, notify)
    with pytest.raises(ValueError, match="clock initialization"):
        write(_UP, 5600)


def test_alarm_marker_and_capacity_refusal_require_the_repaired_weekly_table() -> None:
    bed = TempurAU("B2", {_TX: _LAST, _RX: _LAST})
    bed.respond("subscribe", _RX, b"", 0, Mock())
    notify = Mock()

    def write(frame: str) -> None:
        bed.respond("write", _TX, bytes.fromhex(frame), 2007, notify)

    write("e780017e091a0c223890")
    write(_WEEKLY)
    with pytest.raises(ValueError, match="alarm record"):
        write("ed8003071e7f030000000000000000e8")  # Correct sum, missing high day bit.
    assert bed.tables[3] == bytes.fromhex("071eff03") + bytes(8)
    write("ed800200ffff0300000000000000008f")  # F-01, signed remaining time.
    assert bed.tables[2] == bytes.fromhex("00ffff03") + bytes(8)
    assert not bed.intended("alarm:overflow", "ValueError", _LIMIT, declared=True)
    write(_FULL)
    assert bed.intended("alarm:overflow", "ValueError", _LIMIT, declared=True)
    assert not bed.intended("alarm:third", "ValueError", _LIMIT, declared=True)
    assert not bed.intended("alarm:overflow", "ValueError", "other", declared=True)
    assert not bed.intended("alarm:overflow", "ValueError", _LIMIT, declared=False)
    write(_WEEKLY)
    assert not bed.intended("alarm:overflow", "ValueError", _LIMIT, declared=True)
    notify.assert_not_called()


async def test_e1_only_keys_and_missing_roles() -> None:
    scenario, layout = wire_inputs.case(_APP)
    e1 = replace(scenario, entry_data={"product_type": "E1"})
    case = await wire_snapshot.capture_scenario(e1, layout, family=_APP)
    assert not case.get("gaps")
    commands = case["commands"]
    # E1 binds btnFlatE, btnTVE and btnResetE. Only the unsuffixed views are idle.
    for name, frame in (
        ("preset_flat", "e5fe1600000008fe"),
        ("button:anti_snooze", "e5fe160080000086"),
        ("button:music", "e5fe160000010005"),
    ):
        assert commands[name]["writes"] == [[0, _TX, True, frame, 1, 0]]
    for key, frame in (("tv", "e5fe1600400000c6"), ("reset", "e5fe1600100008ee")):
        assert commands[f"button:{key}"]["writes"] == [
            [0, _TX, True, frame, 10, 107],
            [1000, _TX, True, _ZERO, 1, 0],
        ]
    # The five switch arms without an E1 listener still have valid builder bytes.
    bed = TempurAU("E1", {})
    notify = Mock()
    bed.respond("subscribe", _RX, b"", 0, notify)
    bed.respond("write", _TX, bytes.fromhex("e780017e091a0c223890"), 2000, notify)
    for key, frame in (
        ("level", "e5fe160001000005"),
        ("tilt_up", "e5fe1610000000f6"),
        ("tilt_down", "e5fe1620000000e6"),
        ("massage_head_decrease", "e5fe160000800086"),
        ("massage_foot_decrease", "e5fe160000000105"),
    ):
        assert f"button:{key}" not in commands
        with pytest.raises(ValueError, match="Unknown TEMPUR AU key for this layout"):
            bed.respond("write", _TX, bytes.fromhex(frame), 2007, notify)
    for role in (_TX, _RX):
        missing = {"services": {_LAST: [role]}}
        assert build(Route(_APP, None, _APP, missing, e1.entry_data)) is None
        case = await wire_snapshot.capture_scenario(e1, missing, family=_APP)
        connect = case["commands"]["connect"]
        assert (connect["error"], connect["detail"], connect["writes"]) == (
            "ConnectionError",
            "The selected app requires both write and notification characteristics",
            [],
        )


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("sid", [_APP, _D1])
def test_session_keys_pulses_and_renewed_holds(sid: str, instant: int) -> None:
    data = wire_store.load(family=_APP)
    case = data["scenarios"][sid]
    info, commands = case["info"], case["commands"]
    assert info["receiver"] == "model" and info["time_controls"] == ["clock", "alarm"]
    assert not info.get("gaps") and not info.get("interrupted_writes")
    assert {name for name, row in commands.items() if row.get("intended")} == {"alarm:overflow"}
    trace = wire_contract.timeline(case, data["chars"], instant)
    writes: dict[str, list[tuple[int, str]]] = defaultdict(list)
    for ordinal, op in enumerate(trace.operations, 1):
        if op.kind == "notify":
            assert op.characteristic == _RX
            if sid == _D1:
                assert info["gatt_services"][str(ordinal)] == _LAST_RX
        else:
            assert op.characteristic == _TX and op.kind is (sid == _APP)
            if sid == _D1:
                assert info["gatt_services"][str(ordinal)] == _LAST
        writes[op.command].append((op.at_ms - commands[op.command]["at_ms"], op.payload.hex()))

    # Startup and reconnect use the local calendar two seconds after discovery.
    startup = ("e780017e000203040709", "e780017e061002133ab4")[instant]
    resumed = (
        ("e780017e000203042ce4", "e780017e0610021423ca")
        if sid == _APP
        else ("e780017e0002030438d8", "e780017e061002142fbe")
    )[instant]
    assert writes.pop("connect") == [(0, ""), (2000, startup)]
    assert commands["head_up"]["at_ms"] == 2507
    assert writes.pop("sync_clock") == [
        (0, ("e780017e0002030414fc", "e780017e061002140be2")[instant])
    ]
    assert writes.pop("fault:link_loss") == [(0, _DOWN), (107, _DOWN)]
    assert writes.pop("reconnect:fault:link_loss") == [(0, ""), (2000, resumed)]
    assert commands["reconnect:fault:link_loss"]["handles"][0][0] == 258

    def held(name: str, key: str) -> None:
        sequence = writes.pop(name)
        end, release = sequence.pop()
        assert end in (1000, 1001) and release == _ZERO
        assert sequence == [(i * 107, key) for i in range(10)]

    for axis, alias, cover, up, down in (
        ("head", "head", "back", _UP, _DOWN),
        ("foot", "feet", "legs", "e5fe160400000002", "e5fe1608000000fe"),
    ):
        for direction, action, key in (("up", "open", up), ("down", "close", down)):
            held(f"{alias}_{direction}", key)
            held(f"{cover}_{direction}", key)
            held(f"hold_{axis}_{direction}", key)
            held(f"cover:{cover}_{action}", key)
            assert writes.pop(f"stop:{cover}_{action}") == [
                (0, key),
                (107, key),
                (214, key),
                (300, _ZERO),
                (307, _ZERO),
            ]
        for name in (f"{alias}_stop", f"{cover}_stop", f"cover:{cover}_stop"):
            assert writes.pop(name) == [(0, _ZERO)]
    assert writes.pop("stop_all") == [(0, _ZERO)]
    holds = {"reset": "e5fe1600100008ee"}
    pulses = {
        "button:timer": _TIMER,
        "timer:next": _TIMER,
        "after_reconnect:timer": _TIMER,
        "button:massage_foot_add": "e5fe160004000002",
        "button:massage_head_add": "e5fe1600080000fe",
    }
    singles = {
        "preset_flat": "e5fe1600000008fe",
        "button:zero_g": "e5fe1600100000f6",
        "rename_device": "ef0242656400000000000000000000000003",
        "rename:trimmed": "ef0242656400000000000000000000000003",
        "rename:limit": "ef0231323334353637383930313233340037",
    }
    if sid == _D1:
        holds.update(
            lounge="e5fe1600200000e6",
            tv="e5fe1600400000c6",
            tilt_up="e5fe1610000000f6",
            tilt_down="e5fe1620000000e6",
            lumbar_up="e5fe1640000000c6",
            lumbar_down="e5fe168000000086",
        )
        pulses |= {
            "button:massage_head_decrease": "e5fe160000800086",
            "button:massage_foot_decrease": "e5fe160000000105",
        }
        singles |= {"button:level": "e5fe160001000005", "button:light": "e5fe160000020004"}
    else:
        singles |= {
            "button:memory_level_1": "e5fe1600000800fe",
            "button:memory_level_2": "e5fe1600001000f6",
            "button:memory_level_3": "e5fe1600002000e6",
        }
    for control, key in holds.items():
        held(f"hold_{control}", key)
        held(f"button:{control}", key)
    for name, key in pulses.items():
        assert writes.pop(name) == [(0, key), (307, _ZERO)]
    for name, key in singles.items():
        assert writes.pop(name) == [(0, key)]
    for end, count, zeros in (
        ("expire", 19, [(2000, _ZERO)]),
        ("stop", 13, [(1375, _ZERO), (1382, _ZERO)]),
    ):
        name = f"lease:{end}"
        row = commands[name]
        assert (row["call"]["duration_ms"], row["call"]["renew_after_ms"]) == (1200, 800)
        assert (row["before_release"], row["ended_ms"]) == (count, zeros[0][0])
        assert writes.pop(name) == [(i * 107, _UP) for i in range(count)] + zeros
    for name in ("stop_wake_routine", "button:dismiss_alarm"):
        assert writes.pop(name) == [(0, _DISMISS), (407, _DISMISS)]
    for name, frame in (
        ("weekly", _WEEKLY),
        ("clear", "ed800200000000000000000000000090"),
        ("monday", "ed800306058200000000000000000002"),
        ("early", "ed80030600ff03000000000000000087"),
        ("quiet", "ed80030600ff03070fff000000000072"),
        ("third", _FULL),
    ):
        assert writes.pop(f"alarm:{name}") == [(0, frame)]
    # Changing slot 1 clears its old table before writing the same-day delta.
    once = ("ed800204193703000000000000000039", "ed8002050a040300000000000000007a")[instant]
    assert writes.pop("alarm:once") == [(0, "ed80030000000000000000000000008f"), (507, once)]
    overflow = commands["alarm:overflow"]
    assert (overflow["error"], overflow["detail"], overflow["writes"]) == ("ValueError", _LIMIT, [])
    assert writes.pop("stop:after_recall") == [
        (0, singles["preset_flat"]),
        (7, _UP),
        (107, _UP),
        (114, _ZERO),
    ]
    assert not writes


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("sid", [_APP, _D1])
def test_timer_notifications_suppress_flagged_samples_and_survive_reconnect(
    sid: str, instant: int
) -> None:
    data = wire_store.load(family=_APP)
    case = data["scenarios"][sid]
    trace = wire_contract.timeline(case, data["chars"], instant)
    reports = []
    for at, trigger, kind, uuid, frame, subscription in trace.device:
        if kind == "disconnect":
            assert [at, trigger, uuid, frame, subscription] == [
                case["commands"]["fault:link_loss"]["at_ms"] + 155,
                "before:fault:link_loss",
                "-",
                "",
                "link_loss",
            ]
            continue
        op = trace.operations[trigger - 1]
        assert kind == "notify" and uuid == _RX
        assert op.kind == "notify" or op.payload.hex() == _TIMER
        assert at == op.at_ms + (0 if op.kind == "notify" else 7)
        assert subscription == int(
            op.command in ("reconnect:fault:link_loss", "after_reconnect:timer")
        )
        reports.append((op.command, frame))
    assert reports == [
        ("connect", "00" * 15),
        ("connect", "00" * 14 + "ff0000000000"),
        ("button:timer", "00" * 20),
        ("button:timer", "00" * 14 + "0100"),
        ("timer:next", _FILTERED),
        ("timer:next", _TWENTY),
        ("reconnect:fault:link_loss", _FILTERED),
        ("reconnect:fault:link_loss", _TWENTY),
        ("after_reconnect:timer", _FILTERED_19),
        ("after_reconnect:timer", "00" * 15 + "03000000"),
    ]
    assert trace.published == [
        [trace.device[i - 1][0], i, "state", "app_timer_status", minutes]
        for i, minutes in ((2, 0), (4, 10), (6, 20), (9, 20), (11, 30))
    ]


async def test_replay_detects_a_suppressed_nineteen_byte_timer() -> None:
    data = wire_store.load(family=_APP)
    assert await wire_snapshot.replay(data, [_APP], require_full=True) == {}
    event = data["scenarios"][_APP]["info"]["device"][-1]
    assert event[4] == "00" * 15 + "03000000"
    event[4] = _FILTERED_19
    failures = await wire_snapshot.replay(data, [_APP], require_full=True)
    assert "published length" in failures[_APP]
