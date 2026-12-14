"""Independent P1 literals from N32 Motion Bed 1.1.14 and its alarm repair vectors."""

from collections import defaultdict
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from scripts import wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.n32_motion_bed import build
from scripts.wire_contract import Operation, Timeline, read_json, timeline

_PATH = Path(__file__).parent / "fixtures/wire_snapshot/n32_motion_bed.json"
_SERVICE = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_UPPER_UP = bytes.fromhex("05 02 00 00 00 05 00")
_STOP = bytes.fromhex("05 02 00 00 00 00 00")


def _reports(stream: Timeline, command: str, slot: int) -> list[tuple[str, dict[str, object]]]:
    reports = []
    prefix = f"n32_alarm_{slot}"
    for ordinal, (at, trigger, kind, uuid, payload, *_) in enumerate(stream.device, 1):
        if (
            kind != "notify"
            or stream.operations[trigger - 1].command != command
            or payload[2:4] != f"{11 + slot:02x}"
        ):
            continue
        assert (kind, uuid, payload[:2]) == ("notify", _RX, "a5")
        state: dict[str, object] = {}
        for stamp, device, status, key, value in stream.published:
            if (stamp, device, status) == (at, ordinal, "state") and (
                key == prefix or key.startswith(prefix + "_")
            ):
                # Unsubscribe can invalidate the report at the same virtual instant.
                field = key.removeprefix(prefix + "_") if key != prefix else "time"
                state.setdefault(field, value)
        reports.append((payload, state))
    return reports


@pytest.mark.parametrize("instant", (0, 1))
def test_wire_clock_and_alarm_readback(instant: int) -> None:
    fixture = read_json(_PATH)
    case = fixture["scenarios"]["n32_motion_bed"]
    info = case["info"]
    assert info["receiver"] == "model" and not info.get("gaps")
    assert info["time_controls"] == ["clock", "alarm"]
    stream = timeline(case, fixture["chars"], instant)
    writes: dict[str, list[Operation]] = defaultdict(list)
    for op in stream.operations:
        if op.kind in ("notify", "unnotify"):
            assert op.characteristic == _RX
        else:
            assert op.kind is True and op.characteristic == _TX
            writes[op.command].append(op)
    assert [(op.command, op.kind) for op in stream.operations if type(op.kind) is str] == [
        ("connect", "notify"),
        ("reconnect:fault:link_loss", "notify"),
        ("notify:stop", "unnotify"),
    ]
    assert not any(row[2] == "position" for row in stream.published)

    startup_clock = ("07041a010205030405", "07041a071004021338")[instant]
    assert [op.payload.hex() for op in writes["connect"]] == ["00c0", "00d0", "00e0", startup_clock]
    assert writes["connect"][-1].at_ms == 500
    (sync,) = writes["sync_clock"]
    capture = fixture["capture"]["instants"][instant]
    start = datetime.fromisoformat(capture["utc"]).replace(tzinfo=UTC)
    sent = (start + timedelta(milliseconds=sync.at_ms)).astimezone(ZoneInfo(capture["zone"]))
    assert sync.payload == bytes.fromhex(startup_clock)[:6] + bytes(
        (sent.hour, sent.minute, sent.second)
    )

    # Repair F2 Monday and both halves of the one-shot date transform.
    once_week = ("40", "10")[instant]  # Friday 03:04 has passed 02:30; Thursday 02:20 has not.
    for command, slot, frames, report, values in (
        (
            "alarm:recurring",
            1,
            ("07058205061e00010100", "00c0"),
            "a50c00008205061e00010000",
            ("06:30", True, "m1", 130, [6, 30, 130, 5, 1]),
        ),
        (
            "alarm:once",
            2,
            (f"0706{once_week}06021e00010100", "00d0"),
            f"a50d0000{once_week}06021e00010000",
            ("02:30", True, "m2", 0, [2, 30, 0, 6, 1]),
        ),
        (
            "alarm:third_slot",
            3,
            ("07078109082d00010100", "00e0"),
            "a50e00008109082d00010101",
            ("08:45", True, "flat", 129, [8, 45, 129, 9, 1]),
        ),
        (
            "alarm:disable",
            1,
            ("00c0", "07058205061e00000100", "00c0"),
            "a50c00008205061e00000000",
            ("06:30", False, "m1", 130, [6, 30, 130, 5, 0]),
        ),
        (
            "alarm:delete",
            3,
            ("07070000000000000100", "00e0"),
            "a50e00000000000000000101",
            (None, False, None, 0, None),
        ),
    ):
        assert tuple(op.payload.hex() for op in writes[command]) == frames
        last_report, state = _reports(stream, command, slot)[-1]
        assert last_report == report
        assert tuple(state[k] for k in ("time", "enabled", "mode", "week", "record")) == values
        assert state["fresh"] is True

    assert _reports(stream, "connect", 2)[0] == (
        "a50d00003e05061e00010000",
        {
            "time": "06:30",
            "enabled": True,
            "mode": "m1",
            "week": 0,
            "ab": 0,
            "soft": 0,
            "fresh": True,
            "record": [6, 30, 0, 5, 1],
        },
    )
    assert _reports(stream, "connect", 3)[0] == (
        "a50e00007f04160500000101",
        {
            "time": "22:05",
            "enabled": False,
            "mode": "m3",
            "week": 127,
            "ab": 1,
            "soft": 1,
            "fresh": True,
            "record": [22, 5, 127, 4, 0],
        },
    )
    assert [(key, value) for _, _, _, key, value in stream.published[-3:]] == [
        (f"n32_alarm_{slot}_fresh", False) for slot in (1, 2, 3)
    ]

    loss = case["commands"]["fault:link_loss"]
    assert loss["intended"] and loss["elapsed_ms"] == 7
    assert [op.payload for op in writes["fault:link_loss"]] == [_UPPER_UP]
    assert [event for event in stream.device if event[2] == "disconnect"] == [
        [loss["at_ms"] + 3, "before:fault:link_loss", "disconnect", "-", "", "link_loss"],
    ]
    reconnect_clock = ("07041a01020503042e", "07041a071004021425")[instant]
    assert [op.payload.hex() for op in writes["reconnect:fault:link_loss"]] == [
        "00c0",
        "00d0",
        "00e0",
        reconnect_clock,
    ]
    assert [op.payload.hex() for op in writes["after_reconnect:refresh"]] == [
        "00c0",
        "00d0",
        "00e0",
    ]
    cleared = _reports(stream, "alarm:delete", 3)
    for command in ("reconnect:fault:link_loss", "after_reconnect:refresh"):
        assert _reports(stream, command, 3) == cleared
        report, state = _reports(stream, command, 1)[0]
        assert report == "a50c00008205061e00000000"
        assert (state["time"], state["enabled"], state["week"], state["fresh"]) == (
            "06:30",
            False,
            130,
            True,
        )


def test_renewal_explicit_stop_and_memory_hold() -> None:
    fixture = read_json(_PATH)
    case = fixture["scenarios"]["n32_motion_bed"]
    for instant in (0, 1):
        stream = timeline(case, fixture["chars"], instant)
        for end, deadline, releases in (("expire", 2000, 1), ("stop", 1375, 2)):
            name = f"lease:{end}"
            row = case["commands"][name]
            assert row["call"]["renew_after_ms"] == 750
            assert row["call"]["duration_ms"] == 1250 < row["ended_ms"] == deadline
            ops = [op for op in stream.operations if op.command == name]
            # N32 releases the gesture and sends a separate global STOP.
            assert [op.payload for op in ops] == [_UPPER_UP] * row["before_release"] + [
                _STOP
            ] * releases
            assert [op.at_ms - ops[0].at_ms for op in ops] == [
                *range(0, deadline, 200),
                *(deadline + 7 * i for i in range(releases)),
            ]
        hold = [op for op in stream.operations if op.command == "hold:memory_threshold"]
        assert [op.payload.hex() for op in hold[:-1]] == ["05020001000000"] * 27
        assert hold[-1].payload == _STOP and hold[-1].at_ms - hold[0].at_ms == 5300
        assert not any(op.kind in ("read", "pair") for op in stream.operations)

    rejected = {
        name
        for name, row in case["commands"].items()
        if row["status"] == "error" and row.get("intended") and not row["writes"]
    }
    assert rejected == {
        "lumbar_up",
        "lumbar_down",
        "preset_anti_snore",
        "lights_toggle",
        "lights_on",
        "lights_off",
        "massage_toggle",
        "massage_head_down",
        "massage_head_up",
        "massage_mode_step",
        "memory_program_1",
        "memory_program_2",
        "memory_program_3",
    }


async def test_replay_detects_valid_readback_for_a_different_alarm_time() -> None:
    snapshot = wire_store.load(family="n32_motion_bed")
    assert await wire_snapshot.replay(snapshot, ["n32_motion_bed"], require_full=True) == {}
    readback = next(
        row
        for row in snapshot["scenarios"]["n32_motion_bed"]["info"]["device"]
        if row[4] == "a50c00008205061e00010000"
    )
    readback[4] = "a50c00008205061f00010000"
    failures = await wire_snapshot.replay(snapshot, ["n32_motion_bed"], require_full=True)
    assert "published" in failures["n32_motion_bed"]


def test_receiver_rejects_dormant_keys_and_requires_release() -> None:
    props = {_TX: ["write"], _RX: ["notify"]}
    layout = {"services": {_SERVICE: [_TX, _RX]}, "properties": props}
    route = Route("n32_motion_bed", None, "arbitrary label", layout, {})
    assert build(replace(route, variant="sleep")) is None
    assert (
        build(
            replace(
                route, layout={**layout, "properties": {**props, _TX: ["write-without-response"]}}
            )
        )
        is None
    )
    assert (
        build(replace(route, layout={**layout, "properties": {**props, _RX: ["indicate"]}}))
        is not None
    )
    recipe = build(route)
    assert recipe is not None
    notifications: list[tuple[str, bytes]] = []

    def notify(uuid: str, data: bytes) -> None:
        notifications.append((uuid, data))

    receive = recipe.bed.respond
    receive("subscribe", _RX, b"", 0, notify)
    receive("write", _TX, bytes.fromhex("070419081b030c2238"), 0, notify)  # Report v-clock-1.
    receive("write", _TX, bytes.fromhex("07041a0b0c04173b01"), 0, notify)  # Report v-clock-2.
    with pytest.raises(ValueError, match="clock weekday"):
        receive("write", _TX, bytes.fromhex("07041a0b0c03173b01"), 0, notify)
    with pytest.raises(ValueError, match="No live P1 command"):
        receive(
            "write", _TX, bytes.fromhex("05020000000100"), 7, notify
        )  # Dormant individual upper.
    receive("write", _TX, _UPPER_UP, 7, notify)
    with pytest.raises(ValueError, match="without STOP"):
        receive("before", "-", b"", 100, notify)
    receive("write", _TX, _UPPER_UP, 207, notify)
    receive("write", _TX, _STOP, 218, notify)
    receive("before", "-", b"", 218, notify)
    assert not notifications

    intended = recipe.bed.intended
    assert intended("lumbar_up", "KeyError", "'lumbar_up'", declared=False)
    assert intended("lumbar_up", "KeyError", "'head_up'", declared=False) is None
    assert intended("lumbar_up", "KeyError", "'lumbar_up'", declared=True) is None
