"""Serta MP Remote 1.1 BLE control, pulse, rename and parser vectors."""

from collections import defaultdict

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.serta_mp_remote import SertaMP, build

_APP = "serta_mp_remote"
_SPLIT = "serta_mp_remote:split_wwr"
_WRITE = "0000ffe9-0000-1000-8000-00805f9b34fb"
_STATUS = "0000ffe4-0000-1000-8000-00805f9b34fb"
_LAST = "0000fff2-0000-1000-8000-00805f9b34fb"
_ZERO = "e5fe160000000006"
_UP = "e5fe160100000005"
_DOWN = "e5fe160200000004"
_FOOT_UP = "e5fe160400000002"
_FOOT_DOWN = "e5fe1608000000fe"
_MOVING = "0000007d0ca324000000000000030200"
_IDLE = "000000ffffffff00000000000000ff00"
_FILTERED = "0000008c3c932d000000000000200100"


def test_current_handles_and_release_are_required() -> None:
    _, layout = wire_inputs.case(_SPLIT)
    route = Route(_APP, None, "other label", layout, {"product_type": "standard"})
    recipe = build(route)
    assert recipe and isinstance(recipe.bed, SertaMP)
    bed = recipe.bed
    assert bed.write_service == _LAST
    for missing in (_WRITE, _STATUS):
        incomplete = {"services": {"service": [_WRITE, _STATUS]}}
        incomplete["services"]["service"].remove(missing)
        assert build(Route(_APP, None, _APP, incomplete, {})) is None
    assert build(Route(_APP, None, _APP, layout, {"product_type": "Classic"})) is None

    reports: list[str] = []

    def notify(uuid: str, frame: bytes) -> None:
        assert uuid == _STATUS
        reports.append(frame.hex())

    def send(frame: str, ms: int = 0) -> None:
        bed.respond("write", _WRITE, bytes.fromhex(frame), ms, notify)

    with pytest.raises(ValueError, match="subscription"):
        send(_UP)
    bed.respond("subscribe", _STATUS, b"", 0, notify)
    assert reports == [_FILTERED, _IDLE]
    with pytest.raises(ValueError, match="last FFE9"):
        bed.respond_gatt(
            "write", next(iter(layout["services"])), _WRITE, bytes.fromhex(_UP), 0, notify
        )
    with pytest.raises(ValueError, match="checksum"):
        send("e5fe160100000004")
    with pytest.raises(ValueError, match="unknown MP Remote key"):
        send("e5fe160300000003")  # P1 has no combined head up + down key.
    with pytest.raises(ValueError, match="missing MP Remote pulse"):
        send("e5fe170080008005")
    send(_UP)
    send(_UP, 200)
    with pytest.raises(ValueError, match="before release"):
        send(_DOWN, 210)
    with pytest.raises(ValueError, match="without release"):
        bed.respond("before", "-", b"", 220, notify)
    send(_ZERO, 400)
    assert reports[-1] == "0000001402ffff00000000000000ff00"
    bed.respond("disconnect", "-", b"", 500, notify)
    with pytest.raises(ValueError, match="subscription"):
        send(_UP, 510)

    assert bed.intended("sync_clock", "ValueError", "This bed has no clock", declared=False)
    assert not bed.intended("sync_clock", "ValueError", "This bed has no clock", declared=True)
    assert not bed.intended(
        "stop_wake_routine", "ValueError", "This bed has no clock", declared=False
    )


@pytest.mark.parametrize("sid", [_APP, _SPLIT])
@pytest.mark.parametrize("instant", [0, 1])
def test_p1_commands_and_session(sid: str, instant: int) -> None:
    snapshot = wire_store.load(family=_APP)
    case = snapshot["scenarios"][sid]
    info, commands = case["info"], case["commands"]
    assert info["receiver"] == "model" and info["time_controls"] == []
    assert not info.get("gaps") and not info.get("interrupted_writes")
    assert {name for name, row in commands.items() if row.get("intended")} == {
        "sync_clock",
        "stop_wake_routine",
    }
    timeline = wire_contract.timeline(case, snapshot["chars"], instant)
    writes: dict[str, list[tuple[int, str]]] = defaultdict(list)
    subscriptions = []
    for ordinal, op in enumerate(timeline.operations, 1):
        if op.kind == "notify":
            assert op.characteristic == _STATUS
            subscriptions.append((op.command, ordinal))
            continue
        assert op.characteristic == _WRITE and op.kind is (sid == _APP)
        if sid == _SPLIT:
            assert info["gatt_services"][str(ordinal)] == _LAST
        writes[op.command].append((op.at_ms - commands[op.command]["at_ms"], op.payload.hex()))

    assert [name for name, _ in subscriptions] == ["connect", "reconnect:fault:link_loss"]
    for number, (_, ordinal) in enumerate(subscriptions):
        reports = [row[2:] for row in timeline.device if row[1] == ordinal]
        idle = _IDLE if not number else "0000007d0ca324000000000000000200"
        assert reports == [
            ["notify", _STATUS, _FILTERED, number],
            ["notify", _STATUS, idle, number],
        ]
    for name in ("sync_clock", "stop_wake_routine", "async_refresh_diagnostics"):
        assert name not in writes
    timer = next(i for i, op in enumerate(timeline.operations, 1) if op.command == "button:timer")
    ((index, report),) = ((i, row) for i, row in enumerate(timeline.device, 1) if row[1] == timer)
    assert report == [
        commands["button:timer"]["at_ms"] + 7,
        timer,
        "notify",
        _STATUS,
        "0000006f1b2918000000000000000200",
        0,
    ]
    assert [report[0], index, "state", "app_timer_status", 20] in timeline.published

    def held(name: str, frame: str) -> None:
        assert writes[name][:-1] == [(i * 107, frame) for i in range(10)]
        release, value = writes[name][-1]
        assert value == _ZERO and 1000 <= release <= 1001

    for axis, cover, up, down in (
        ("head", "back", _UP, _DOWN),
        ("foot", "legs", _FOOT_UP, _FOOT_DOWN),
    ):
        for direction, action, frame in (("up", "open", up), ("down", "close", down)):
            held(f"hold_{axis}_{direction}", frame)
            held(f"{cover}_{direction}", frame)
            held(f"{'feet' if axis == 'foot' else axis}_{direction}", frame)
            held(f"cover:{cover}_{action}", frame)
            assert writes[f"stop:{cover}_{action}"] == [
                (0, frame),
                (107, frame),
                (214, frame),
                (300, _ZERO),
                (307, _ZERO),
            ]
    for name in (
        "head_stop",
        "back_stop",
        "feet_stop",
        "legs_stop",
        "cover:back_stop",
        "cover:legs_stop",
        "stop_all",
    ):
        assert writes[name] == [(0, _ZERO)]
    for name, frame in {
        "lounge": "e5fe1600200000e6",
        "tv": "e5fe1600400000c6",
        "reset": "e5fe1600100008ee",
        "tiltup": "e5fe1610000000f6",
        "tiltdown": "e5fe1620000000e6",
        "lumbarup": "e5fe1640000000c6",
        "lumbardown": "e5fe168000000086",
    }.items():
        held(f"hold_{name}", frame)
        held(f"button:{name}", frame)

    for name, frame in {
        "preset_flat": "e5fe1600000008fe",
        "button:zg": "e5fe1600100000f6",
        "button:level": "e5fe160001000005",
        "button:m4": "e5fe160080000086",
        "button:masfootadd": "e5fe160004000002",
        "button:masfootmin": "e5fe160000000105",
        "button:masheadadd": "e5fe1600080000fe",
        "button:masheadmin": "e5fe160000800086",
        "button:timer": "e5fe160002000004",
        "rename_device": "ef0242656400000000000000000000000003",
        "rename:limit": "ef024142434445464748494a4b4c4d4e0025",
        "rename:accent": "ef02c300000000000000000000000000004b",
        "rename:surrogate": "ef02f09f000000000000000000000000007f",
        "position_back_30": "e5fe176f1b0080fb",
        "position_legs_22": "e5fe170080291844",
        "target:head": "e5fe177d0c0080fc",
        "target:foot": "e5fe170080a324be",
    }.items():
        assert writes[name] == [(0, frame)]

    # Local edits start from the last reported position and send nothing until release.
    for name, short, long in (
        ("head_target_up", "e5fe17d92000808c", "e5fe17a1260080be"),
        ("head_target_down", "e5fe176f1b0080fb", "e5fe176f1b0080fb"),
        ("foot_target_up", "e5fe170080131d55", "e5fe170080e22182"),
        ("foot_target_down", "e5fe170080291844", "e5fe170080291844"),
    ):
        assert writes[f"hold_{name}"] == [(1000, short)]
        assert writes[f"button:{name}"] == [(2000, long)]

    slots = (
        ["e5fe177d0ca324b5"] * 3 + ["e5fe177d0c00007c"]
        if sid == _APP
        else ["e5fe170000000005", "e5fe17500197021b", "e5fe17463cbd2c9a", "e5fe178c3c932d7d"]
    )
    for slot, expected in enumerate(slots, 1):
        assert writes[f"memory_recall_{slot}"] == [(0, expected)]
    assert writes["memory:observe"] == [(0, slots[0])]

    for end, count, release in (
        ("expire", 19, [(2000, _ZERO)]),
        ("stop", 13, [(1375, _ZERO), (1382, _ZERO)]),
    ):
        name = f"lease:{end}"
        row = commands[name]
        assert row["call"]["renew_after_ms"] == 800 and row["call"]["duration_ms"] == 1200
        assert row["ended_ms"] == release[0][0] and row["before_release"] == count
        assert writes[name] == [(i * 107, _UP) for i in range(count)] + release
        angles = [
            value
            for at, _, kind, key, value in timeline.published
            if row["at_ms"] < at <= row["at_ms"] + row["ended_ms"] + 7
            and (kind, key) == ("position", "back")
        ]
        assert angles == sorted(angles) and angles[-1] > angles[0]

    for name, frames in (
        ("edit:expire", [(350, "e5fe174f0e008028")]),
        # The box drives to the edited target by itself, so Stop ends it with a motor key.
        ("edit:stop", [(350, "e5fe177d0c0080fc"), (357, _UP), (457, _UP), (464, _ZERO)]),
    ):
        assert commands[name]["before_release"] == 0 and commands[name]["ended_ms"] == 350
        assert writes[name] == frames
    assert writes["after_edit:stop"] == [(0, _UP), (100, _UP), (107, _ZERO)]

    loss = commands["fault:link_loss"]
    assert loss["elapsed_ms"] == 214
    assert writes["fault:link_loss"] == [(0, _DOWN), (107, _DOWN)]
    assert [row for row in timeline.device if row[2] == "disconnect"] == [
        [loss["at_ms"] + 155, "before:fault:link_loss", "disconnect", "-", "", "link_loss"]
    ]
    resumed = commands["reconnect:fault:link_loss"]
    assert resumed["handles"][0][0] == 258
    assert writes["after_reconnect:foot"] == [
        (0, _FOOT_DOWN),
        (107, _FOOT_DOWN),
        (214, _FOOT_DOWN),
        (301, _ZERO),
    ]


@pytest.mark.parametrize("instant", [0, 1])
def test_memory_equality_clears_progress_even_while_moving(instant: int) -> None:
    data = wire_store.load(family=_APP)
    case = data["scenarios"][_APP]
    run = wire_contract.timeline(case, data["chars"], instant)
    assert all(index != 1 for _, index, *_ in run.published)  # Bit 5 filtered.
    ordinal, recall = next(
        (i, op) for i, op in enumerate(run.operations, 1) if op.command == "memory:observe"
    )
    reports = [(i, row) for i, row in enumerate(run.device, 1) if row[1] == ordinal]
    assert [row[0] - recall.at_ms for _, row in reports] == [1607, 1807, 1907]
    assert reports[1][1][2:] == ["notify", _STATUS, _MOVING, 0]
    assert [row[2:] for row in run.published if row[0] == recall.at_ms + 1507] == [
        ["state", "app_memory_request", "active"],
        ["state", "app_memory_head_target", 15],
        ["state", "app_memory_foot_target", 35],
    ]
    for (index, report), active in zip(reports[:2], (True, False), strict=True):
        state = {
            key: value for at, n, _, key, value in run.published if n == index and at == report[0]
        }
        assert state["app_memory_request"] == ("active" if active else "inactive")
        assert state["app_memory_progress_visible"] is active
        assert state["app_head_flag"] is True and state["app_foot_flag"] is True
        assert state["app_timer_status"] == 20
        assert (state["back"], state["legs"]) == ((46, 22) if active else (15, 35))


async def test_replay_uses_reported_head_angle_for_the_next_edit() -> None:
    data = wire_store.load(family=_APP)
    case = data["scenarios"][_APP]
    run = wire_contract.timeline(case, data["chars"], 0)
    target = next(
        i for i, op in enumerate(run.operations, 1) if op.command == "hold_head_target_up"
    )
    (report,) = (row for row in case["info"]["device"] if row[1] == target)
    report[4] = _MOVING  # Valid 15° head reading in place of 35°.
    failures = await wire_snapshot.replay(data, [_APP], require_full=True)
    assert "command hold_head_target_down write" in failures[_APP]
