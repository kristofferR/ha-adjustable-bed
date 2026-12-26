"""ROW Control 2.0 P1 request vectors, local clock and notification filters."""

from collections import defaultdict
from datetime import datetime

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.row_control import RowControl, build

_APP = "row_control"
_BOX = "row_control:zero_g_box"
_WRITE = "0000ffe9-0000-1000-8000-00805f9b34fb"
_STATUS = "0000ffe4-0000-1000-8000-00805f9b34fb"
_LAST = "0000fff4-0000-1000-8000-00805f9b34fb"
_ZERO = "e5fe160000000006"
_HEAD = "e5fe160100000005"
_FOOT = "e5fe160400000002"
_RESET = "e5fe1600100008ee"
_TIMER = "e5fe160002000004"
_WEEKLY = "ed8003071eaa030000000000000000bd"
_FULL = "ed8003071eaa03071eaa03080081035f"
_LIMIT = "Each alarm table supports at most 3 enabled records"
_OFF = "00" * 14 + "ff0000000000"
_TWENTY = "00" * 15 + "02000000"
_THIRTY = "00" * 14 + "0300"


def test_gatt_selection_clock_gate_and_product_keys() -> None:
    scenario, layout = wire_inputs.case(_BOX)
    recipe = build(Route(_APP, None, "any label", layout, scenario.entry_data))
    assert recipe and isinstance(recipe.bed, RowControl)
    bed = recipe.bed
    assert bed.writer == _LAST
    assert build(Route(_APP, None, _APP, {"services": {_LAST: [_WRITE]}}, {})) is None
    assert build(Route(_APP, None, _APP, layout, {"product_type": "Unknown"})) is None
    received: list[str] = []

    def notify(uuid: str, value: bytes) -> None:
        assert uuid == _STATUS
        received.append(value.hex())

    def send(frame: str, ms: int = 2007) -> None:
        assert bed.respond("write", _WRITE, bytes.fromhex(frame), ms, notify) == b""

    clock = "e780017e091a08090adb"  # V10
    with pytest.raises(ValueError, match="subscription"):
        send(clock)
    bed.respond("subscribe", _STATUS, b"", 0, notify)
    with pytest.raises(ValueError, match="last matching writer"):
        bed.respond_gatt(
            "write", next(iter(layout["services"])), _WRITE, bytes.fromhex(clock), 2007, notify
        )
    with pytest.raises(ValueError, match="too early"):
        send(clock, 1999)
    with pytest.raises(ValueError, match="clock initialization"):
        send(_HEAD)
    send(clock)
    assert bed.clock == datetime(2026, 10, 26, 8, 9, 10)
    with pytest.raises(ValueError, match="checksum"):
        send("e5fe160100000004")
    for other_layout in (_RESET, "e5fe1600080000fe", "e5fe1600200000e6"):
        with pytest.raises(ValueError, match="layout"):
            send(other_layout)
    send("e5fe1650000000b6")
    with pytest.raises(ValueError, match="before release"):
        send(_HEAD)
    with pytest.raises(ValueError, match="key release"):
        bed.respond("before", "-", b"", 2100, notify)
    send(_ZERO, 2307)
    assert received == ["00" * 18, _OFF]
    send(_TIMER, 2314)
    with pytest.raises(ValueError, match="pulse repeated"):
        send(_TIMER, 2421)
    send(_ZERO, 2621)
    bed.respond("disconnect", "-", b"", 2700, notify)
    assert bed.clock is None
    with pytest.raises(ValueError, match="subscription"):
        send(_HEAD, 2800)


def test_alarm_rejection_requires_a_full_repeating_table() -> None:
    bed = RowControl(_LAST, zero_g_box=False)

    def send(frame: str) -> None:
        bed.respond(
            "write", _WRITE, bytes.fromhex(frame), 2007, lambda *_: pytest.fail("unsolicited reply")
        )

    bed.respond("subscribe", _STATUS, b"", 0, lambda *_: None)
    send("e780017e091a08090adb")
    send(_WEEKLY)
    send("ed800200ff0000000000000000000091")  # V14, signed relative minute.
    assert bed.tables[2] == bytes.fromhex("00 ff 00 00") + bytes(8)
    with pytest.raises(ValueError, match="alarm record"):
        send("ed8003071e2a0300000000000000003d")  # Correct checksum but missing weekday marker.
    assert bed.tables[3] == bytes.fromhex(_WEEKLY)[3:15]
    assert not bed.intended("alarm:overflow", "ValueError", _LIMIT, declared=True)
    send(_FULL)
    assert bed.intended("alarm:overflow", "ValueError", _LIMIT, declared=True)
    assert not bed.intended("alarm:third", "ValueError", _LIMIT, declared=True)
    assert not bed.intended("alarm:overflow", "ValueError", "Unexpected refusal", declared=True)


@pytest.mark.parametrize("sid", [_APP, _BOX])
@pytest.mark.parametrize("instant", [0, 1])
def test_layout_commands_and_renewed_releases(sid: str, instant: int) -> None:
    data = wire_store.load(family=_APP)
    case = data["scenarios"][sid]
    info, commands = case["info"], case["commands"]
    assert info["receiver"] == "model" and info["time_controls"] == ["clock", "alarm"]
    assert not info.get("gaps") and not info.get("interrupted_writes")
    run = wire_contract.timeline(case, data["chars"], instant)
    box = sid == _BOX
    writes: dict[str, list[tuple[int, str]]] = defaultdict(list)
    for i, op in enumerate(run.operations, 1):
        if op.kind == "notify":
            assert op.characteristic == _STATUS and op.command in (
                "connect",
                "reconnect:fault:link_loss",
            )
        else:
            assert op.characteristic == _WRITE and op.kind is (not box)
            if box:
                assert info["gatt_services"][str(i)] == _LAST
        writes[op.command].append((op.at_ms - commands[op.command]["at_ms"], op.payload.hex()))

    # Winter UTC and summer Kathmandu. The second local date is July 16.
    startup = ("e780017e000203040709", "e780017e061002133ab4")[instant]
    sync = ("e780017e0002030414fc", "e780017e061002140be2")[instant]
    assert writes["connect"] == [(0, ""), (2000, startup)]
    assert commands["head_up"]["at_ms"] == 2507
    assert writes["sync_clock"] == [(0, sync)]
    assert writes["rename_device"] == [(0, "ef0242656400000000000000000000000003")]
    assert writes["rename:accent"] == [(0, "ef02c300000000000000000000000000004b")]
    assert writes["rename:limit"] == [(0, "ef024142434445464748494a4b4c4d4e4fd6")]
    assert writes["preset_flat"] == [(0, "e5fe1600000008fe")]
    assert writes["button:zero_g"] == [(0, "e5fe1600100000f6")]
    for name in ("stop_wake_routine", "button:dismiss_alarm"):
        assert writes[name] == [(0, "e180049a"), (407, "e180049a")]

    def held(name: str, frame: str) -> None:
        assert writes[name][:-1] == [(i * 107, frame) for i in range(10)]
        at, release = writes[name][-1]
        assert release == _ZERO and at in (1000, 1001)

    for hold, motor, cover, up, down in (
        ("head", "head", "back", _HEAD, "e5fe160200000004"),
        ("foot", "feet", "legs", _FOOT, "e5fe1608000000fe"),
    ):
        for direction, action, frame in (("up", "open", up), ("down", "close", down)):
            for name in (
                f"{motor}_{direction}",
                f"{cover}_{direction}",
                f"hold_{hold}_{direction}",
                f"cover:{cover}_{action}",
            ):
                held(name, frame)
            assert writes[f"stop:{cover}_{action}"] == [
                (0, frame),
                (107, frame),
                (214, frame),
                (300, _ZERO),
                (307, _ZERO),
            ]
        for name in (f"{motor}_stop", f"{cover}_stop", f"cover:{cover}_stop"):
            assert writes[name] == [(0, _ZERO)]
    assert writes["stop_all"] == [(0, _ZERO)]
    assert writes["stop:after_recall"] == [
        (0, "e5fe1600000008fe"),
        (7, _HEAD),
        (107, _HEAD),
        (114, _ZERO),
    ]
    actions = {
        "lounge": "e5fe160000010005" if box else "e5fe1600200000e6",
        "anti_snore": "e5fe160080000086",
        "tv": "e5fe1600400000c6",
    }
    if box:
        actions.update(massage_head="e5fe1650000000b6", massage_foot="e5fe16a000000066")
        assert writes["button:light"] == [(0, "e5fe160000020004")]
        assert "button:reset" not in commands and "hold_reset" not in commands
    else:
        actions["reset"] = _RESET
        assert "button:light" not in commands
        assert writes["button:massage_head"] == [(0, "e5fe1600080000fe"), (307, _ZERO)]
        assert writes["button:massage_foot"] == [(0, "e5fe160004000002"), (307, _ZERO)]
    for action, frame in actions.items():
        held(f"hold_{action}", frame)
        held(f"button:{action}", frame)

    for end, count, releases in (("expire", 19, [2000]), ("stop", 13, [1375, 1382])):
        name = f"lease:{end}"
        row = commands[name]
        assert row["before_release"] == count and row["ended_ms"] == releases[0]
        assert row["call"]["renew_after_ms"] == 800 and row["call"]["duration_ms"] == 1200
        assert writes[name] == [(i * 107, _HEAD) for i in range(count)] + [
            (at, _ZERO) for at in releases
        ]

    # Move slot 1 from a repeating alarm to a one-shot alarm at 07:30 local.
    once = ("ed800204193703000000000000000039", "ed8002050a040300000000000000007a")[instant]
    assert writes["alarm:weekly"] == [(0, _WEEKLY)]
    assert writes["alarm:duplicate"] == [(0, "ed8003071eaa03071eaa0300000000eb")]
    assert writes["alarm:third"] == [(0, _FULL)]
    assert {key for key, row in commands.items() if row.get("intended")} == {"alarm:overflow"}
    refused = commands["alarm:overflow"]
    assert refused["detail"] == _LIMIT and refused["writes"] == []
    assert refused["step"] == commands["alarm:third"]["step"] + 1
    assert writes["alarm:remove_second"] == [(0, "ed8003071eaa03080081030000000031")]
    assert writes["alarm:remove_third"] == [(0, _WEEKLY)]
    assert writes["alarm:once"] == [(0, "ed80030000000000000000000000008f"), (507, once)]
    assert writes["alarm:clear_once"] == [(0, "ed800200000000000000000000000090")]
    assert writes["alarm:no_vibration"] == [(0, "ed8003062d82000000000000000000da")]

    fault = commands["fault:link_loss"]
    assert fault["elapsed_ms"] == 214
    assert writes["fault:link_loss"] == [(0, _FOOT), (107, _FOOT)]
    assert [row for row in run.device if row[2] == "disconnect"] == [
        [fault["at_ms"] + 155, "before:fault:link_loss", "disconnect", "-", "", "link_loss"]
    ]
    rebound = "reconnect:fault:link_loss"
    assert commands[rebound]["handles"][0] == [258, _STATUS]
    clock = (
        ("e780017e0002030434dc", "e780017e061002142bc2")
        if box
        else ("e780017e0002030432de", "e780017e0610021429c4")
    )
    assert writes[rebound] == [(0, ""), (2000, clock[instant])]
    for name in ("button:timer", "timer:next", "after_reconnect:timer"):
        assert writes[name] == [(0, _TIMER), (307, _ZERO)]


@pytest.mark.parametrize("sid", [_APP, _BOX])
@pytest.mark.parametrize("instant", [0, 1])
def test_timer_notifications_follow_their_trigger_and_subscription(sid: str, instant: int) -> None:
    data = wire_store.load(family=_APP)
    run = wire_contract.timeline(data["scenarios"][sid], data["chars"], instant)
    expected = []
    for name, rejected, accepted, minutes, sub in (
        ("connect", "00" * 18, _OFF, 0, 0),
        ("button:timer", "00" * 13 + "200100", _THIRTY, 30, 0),
        ("timer:next", "00" * 14 + "2002000000", _TWENTY, 20, 0),
        ("reconnect:fault:link_loss", "00" * 18, _TWENTY, 20, 1),
        ("after_reconnect:timer", "00" * 14 + "200000000000", _OFF, 0, 1),
    ):
        trigger, op = next((i, op) for i, op in enumerate(run.operations, 1) if op.command == name)
        ms = op.at_ms + (0 if op.kind == "notify" else 7)
        rows = [(n, row) for n, row in enumerate(run.device, 1) if row[1] == trigger]
        assert [row for _, row in rows] == [
            [ms, trigger, "notify", _STATUS, payload, sub] for payload in (rejected, accepted)
        ]
        expected.append([ms, rows[-1][0], "state", "app_timer_status", minutes])
    # The app's Zero-G Box timer display callback is empty.
    assert run.published == ([] if sid == _BOX else expected)


async def test_replay_rejects_a_stale_but_well_formed_timer_report() -> None:
    data = wire_store.load(family=_APP)
    rows = data["scenarios"][_APP]["info"]["device"]
    (changed,) = (row for row in rows if row[4] == _THIRTY)
    changed[4] = _TWENTY
    failures = await wire_snapshot.replay(data, [_APP], require_full=True)
    assert "published" in failures[_APP] and "app_timer_status" in failures[_APP]
