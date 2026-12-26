"""Ergomotion 1.6.4 BLE examples from the repaired protocol and GATT selector."""

from collections import defaultdict
from dataclasses import replace
from datetime import datetime
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.ergomotion_app import ErgomotionApp, build

_APP = "ergomotion_app"
_D1 = "ergomotion_app:D1"
_TX = "0000ffe9-0000-1000-8000-00805f9b34fb"
_RX = "0000ffe4-0000-1000-8000-00805f9b34fb"
_LAST_RX = "0000fff3-0000-1000-8000-00805f9b34fb"
_LAST = "0000fff4-0000-1000-8000-00805f9b34fb"
_ZERO = "e5fe160000000006"
_UP = "e5fe160100000005"
_FOOT = "e5fe160400000002"
_TIMER = "e5fe160002000004"
_WEEKLY = "ed8003062d7f030000000000000000da"
_FULL = "ed8003062d0100070f0200081e040019"
_LIMIT = "Each alarm table supports at most 3 enabled records"
_TEN = "00" * 14 + "0100"
_TWENTY = "f1" + "00" * 13 + "0200000000"
_THIRTY = "01" + "00" * 14 + "03000000"
_FILTERED = "00" * 13 + "200100"
_DISMISS_ERROR = "This bed's alarm cannot be dismissed from Home Assistant"


def test_receiver_checks_gatt_layout_release_and_schedule_fields() -> None:
    scenario, layout = wire_inputs.case(_D1)
    route = Route(_APP, None, "arbitrary", layout, scenario.entry_data)
    assert build(replace(route, entry_data={"product_type": "E1"})) is None
    assert build(replace(route, variant="classic")) is None
    recipe = build(route)
    assert recipe and isinstance(recipe.bed, ErgomotionApp)
    bed = recipe.bed
    notify = Mock()

    def write(frame: str) -> None:
        bed.respond("write", _TX, bytes.fromhex(frame), 100, notify)

    with pytest.raises(ValueError, match="subscription"):
        write(_UP)
    bed.respond("subscribe", _RX, b"", 0, notify)
    with pytest.raises(ValueError, match="last matching"):
        bed.respond_gatt(
            "write", next(iter(layout["services"])), _TX, bytes.fromhex(_UP), 1, notify
        )
    with pytest.raises(ValueError, match="invalid e5le"):
        write("e5fe160100000004")
    with pytest.raises(ValueError, match="layout"):
        write("e5fe1600000800fe")  # V25, B2 level 1.
    write(_UP)
    with pytest.raises(ValueError, match="before release"):
        write(_FOOT)
    write(_ZERO)
    write(_TIMER)
    write(_ZERO)
    write(_ZERO)
    with pytest.raises(ValueError, match="release sequence"):
        bed.respond("before", "-", b"", 500, notify)
    write(_ZERO)
    bed.respond("before", "-", b"", 600, notify)
    notify.reset_mock()
    write("e780017e091a173a3b6a")  # V06
    write(_WEEKLY)  # V07
    write("ed800201020303000000000000000087")  # V08
    assert bed.clock == datetime(2026, 10, 26, 23, 58, 59)
    assert bed.tables[2] == bytes.fromhex("01020303") + bytes(8)
    with pytest.raises(ValueError, match="alarm record"):
        write("ed8003062dff0300000000000000005a")  # Valid sum, illegal high day bit.
    assert bed.tables[3] == bytes.fromhex("062d7f03") + bytes(8)
    assert not bed.intended("alarm:overflow", "ValueError", _LIMIT, declared=True)
    write(_FULL)
    assert bed.intended("alarm:overflow", "ValueError", _LIMIT, declared=True)
    assert not bed.intended("alarm:overflow", "ValueError", "other", declared=True)
    assert not bed.intended("alarm:tuesday", "ValueError", _LIMIT, declared=True)
    assert not bed.intended("alarm:overflow", "ValueError", _LIMIT, declared=False)
    notify.assert_not_called()
    bed.respond("disconnect", "-", b"", 650, notify)
    with pytest.raises(ValueError, match="subscription"):
        write(_UP)
    assert bed.intended("stop_wake_routine", "ValueError", _DISMISS_ERROR, declared=False)
    assert not bed.intended("stop_wake_routine", "ValueError", _DISMISS_ERROR, declared=True)
    assert not bed.intended("stop_wake_routine", "ValueError", "other", declared=False)
    assert not bed.intended("sync_clock", "ValueError", _DISMISS_ERROR, declared=False)


@pytest.mark.parametrize("role", [_TX, _RX])
async def test_missing_role_blocks_connection_and_control(role: str) -> None:
    scenario, _ = wire_inputs.case(_APP)
    layout = {"services": {_LAST: [role]}}
    assert build(Route(_APP, None, _APP, layout, scenario.entry_data)) is None
    case = await wire_snapshot.capture_scenario(scenario, layout, family=_APP)
    connect = case["commands"]["connect"]
    assert (connect["error"], connect["detail"], connect["writes"]) == (
        "ConnectionError",
        "The selected app requires both write and notification characteristics",
        [],
    )
    assert case["commands"]["head_up"]["writes"] == []


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("sid", [_APP, _D1])
def test_keys_renewal_alarms_and_disconnect(sid: str, instant: int) -> None:
    data = wire_store.load(family=_APP)
    case = data["scenarios"][sid]
    info, commands = case["info"], case["commands"]
    assert info["receiver"] == "model" and info["time_controls"] == ["clock", "alarm"]
    assert not info.get("gaps") and not info.get("interrupted_writes")
    assert {name for name, row in commands.items() if row.get("intended")} == {
        "stop_wake_routine",
        "alarm:overflow",
    }
    assert commands["stop_wake_routine"]["detail"] == _DISMISS_ERROR
    trace = wire_contract.timeline(case, data["chars"], instant)
    writes: dict[str, list[tuple[int, str]]] = defaultdict(list)
    subscriptions = []
    for ordinal, op in enumerate(trace.operations, 1):
        if op.kind == "notify":
            assert op.characteristic == _RX
            if sid == _D1:
                assert info["gatt_services"][str(ordinal)] == _LAST_RX
            subscriptions.append(op.command)
            continue
        assert op.characteristic == _TX and op.kind is (sid == _APP)
        if sid == _D1:
            assert info["gatt_services"][str(ordinal)] == _LAST
        writes[op.command].append((op.at_ms - commands[op.command]["at_ms"], op.payload.hex()))
    assert subscriptions == ["connect", "reconnect:fault:link_loss"]
    assert commands["head_up"]["at_ms"] == 0

    def held(name: str, key: str, *, delayed_zeros: bool = False) -> None:
        sequence = writes.pop(name)
        end, release = sequence.pop()
        assert end in (1000, 1001) and release == _ZERO
        if delayed_zeros:
            # DOWN schedules three zeros in addition to the final UP.
            assert sequence == [
                (0, key),
                (107, key),
                (214, key),
                (321, key),
                (328, _ZERO),
                (435, key),
                (442, _ZERO),
                (549, key),
                (556, _ZERO),
                (663, key),
                (770, key),
                (877, key),
                (984, key),
            ]
        else:
            assert sequence == [(i * 107, key) for i in range(10)]

    for axis, alias, cover, up, down in (
        ("head", "head", "back", _UP, "e5fe160200000004"),
        ("foot", "feet", "legs", _FOOT, "e5fe1608000000fe"),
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

    special = {"reset": "e5fe1600100008ee"}
    taps = {
        "preset_flat": "e5fe1600000008fe",
        "button:timer": _TIMER,
        "timer:next": _TIMER,
        "after_reconnect:timer": _TIMER,
        "button:zg": "e5fe1600100000f6",
        "button:masheadadd": "e5fe1600080000fe",
        "button:masfootadd": "e5fe160004000002",
    }
    if sid == _D1:
        special.update(
            lounge="e5fe1600200000e6",
            tv="e5fe1600400000c6",
            tiltup="e5fe1610000000f6",
            tiltdown="e5fe1620000000e6",
            lumbarup="e5fe1640000000c6",
            lumbardown="e5fe168000000086",
        )
        taps |= {
            "button:level": "e5fe160001000005",
            "button:light": "e5fe160000020004",
            "button:masheadmin": "e5fe160000800086",
            "button:masfootmin": "e5fe160000000105",
        }
    else:
        taps |= {
            "button:level1": "e5fe1600000800fe",
            "button:level2": "e5fe1600001000f6",
            "button:level3": "e5fe1600002000e6",
        }
    for control, key in special.items():
        held(f"hold_{control}", key, delayed_zeros=True)
        held(f"button:{control}", key, delayed_zeros=True)
    for name, key in taps.items():
        assert writes.pop(name) == [(0, key), (307, _ZERO), (414, _ZERO), (521, _ZERO)]
    assert writes.pop("rename_device") == [(0, "ef0242656400000000000000000000000003")]
    assert writes.pop("rename:limit") == [(0, "ef024142434445464748494a4b4c4d4e4fd6")]
    assert writes.pop("sync_clock") == [
        (0, ("e780017e0002030411ff", "e780017e0610021408e5")[instant])
    ]
    assert writes.pop("alarm:weekly") == [(0, _WEEKLY)]
    # A slot changing type first clears the old weekly table. The one-time
    # target is local 07:30, relative to 03:04:05 UTC or 02:19:56 Kathmandu.
    once = ("ed800204193703000000000000000039", "ed8002050a040300000000000000007a")[instant]
    assert writes.pop("alarm:once") == [(0, "ed80030000000000000000000000008f"), (507, once)]
    assert writes.pop("alarm:clear") == [(0, "ed800200000000000000000000000090")]
    assert writes.pop("alarm:sunday") == [(0, "ed8003062d010000000000000000005b")]
    assert writes.pop("alarm:monday") == [(0, "ed8003062d0100070f02000000000043")]
    assert writes.pop("alarm:tuesday") == [(0, _FULL)]  # V37
    overflow = commands["alarm:overflow"]  # V40
    assert (overflow["error"], overflow["detail"], overflow["writes"]) == ("ValueError", _LIMIT, [])
    for end, count, zeros in (
        ("expire", 19, [(2000, _ZERO)]),
        ("stop", 13, [(1375, _ZERO), (1382, _ZERO)]),
    ):
        name = f"lease:{end}"
        row = commands[name]
        assert (row["call"]["duration_ms"], row["call"]["renew_after_ms"]) == (1200, 800)
        assert (row["before_release"], row["ended_ms"]) == (count, zeros[0][0])
        assert writes.pop(name) == [(i * 107, _UP) for i in range(count)] + zeros
    assert writes.pop("fault:link_loss") == [(0, _FOOT), (107, _FOOT)]
    assert commands["reconnect:fault:link_loss"]["handles"][0][0] == 258
    assert writes.pop("stop:after_recall") == [
        (0, "e5fe1600000008fe"),
        (307, _ZERO),
        (414, _ZERO),
        (521, _ZERO),
        (528, _UP),
        (628, _UP),
        (635, _ZERO),
    ]
    assert not writes


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("sid", [_APP, _D1])
def test_timer_vectors_follow_their_exact_trigger_and_publish_only_valid_samples(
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
        ("connect", _FILTERED),
        ("connect", "00" * 14 + "ff0000000000"),
        ("button:timer", "00" * 17),
        ("button:timer", _TEN),
        ("timer:next", "00" * 14 + "070000000000"),
        ("timer:next", _TWENTY),
        ("reconnect:fault:link_loss", _FILTERED),
        ("reconnect:fault:link_loss", _TWENTY),
        ("after_reconnect:timer", _THIRTY),
    ]
    assert trace.published == [
        [trace.device[i - 1][0], i, "state", "app_timer_status", minutes]
        for i, minutes in ((2, 0), (4, 10), (6, 20), (9, 20), (10, 30))
    ]


async def test_replay_detects_a_different_valid_nineteen_byte_timer() -> None:
    data = wire_store.load(family=_APP)
    assert await wire_snapshot.replay(data, [_D1], require_full=True) == {}
    event = next(e for e in data["scenarios"][_D1]["info"]["device"] if e[4] == _TWENTY)
    event[4] = _THIRTY
    failures = await wire_snapshot.replay(data, [_D1], require_full=True)
    assert "published at" in failures[_D1]
