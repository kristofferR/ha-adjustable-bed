"""Comfort Enhancements 1.0.3 P1 literals and capture behavior."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from scripts import wire_contract, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.comfort_enhancements import ComfortEnhancements, build

_FFE9 = "0000ffe9-0000-1000-8000-00805f9b34fb"
_FFE4 = "0000ffe4-0000-1000-8000-00805f9b34fb"
_MOVE_DOWN = bytes.fromhex("e5fe160000000204")  # cmd_head_off
_RELEASE = bytes.fromhex("e5fe160000000006")  # cmd_stop
_PRESET_STOP = bytes.fromhex("e5fe160100000005")  # cmd_position_STOP


def test_receiver_applies_artifact_vectors_and_rejects_altered_fields() -> None:
    recipe = build(Route("comfort_enhancements", "mc2", "arbitrary-label", {}, {}))
    assert recipe and isinstance(recipe.bed, ComfortEnhancements)
    bed = recipe.bed
    notifications = []

    def write(frame: str | bytes, at_ms: int = 0) -> None:
        payload = bytes.fromhex(frame) if isinstance(frame, str) else frame
        bed.respond("write", _FFE9, payload, at_ms, lambda *args: notifications.append(args))

    write(_MOVE_DOWN)
    write(_MOVE_DOWN, 200)
    write(_PRESET_STOP, 250)
    assert bed.motion == (2, 0)  # Preset STOP does not end manual movement.
    write(_RELEASE, 300)
    assert bed.motion is None and bed.last_stroke == (2, 300)
    write("e5fe1620000008de", 307)  # cmd_MemoryA_save
    write("e5fe1601000008fd", 314)  # cmd_MemoryA_call
    assert bed.memories == {8: {2: 300}} and bed.preset == 8
    write(_PRESET_STOP, 321)
    assert bed.preset is None

    write("e5fe1631000001d4", 328)  # led_on
    write("e5fe1610000030c6", 335)  # timer1
    write("e5fe1610000013e3", 542)  # cmd_head_intense3
    assert bed.light and bed.timer_minutes == 10 and bed.massage["head"] == 3
    write("e2fe163b3a170677")  # clock_saturday
    assert bed.clock == (23, 58, 59, 6)
    write("ebfe161e0f142d0602041133f84a")  # alarm_A
    assert bed.alarm == (6, 45, 4, True, 0xF8)
    with pytest.raises(ValueError, match="invalid Comfort Enhancements alarm fields"):
        write("ebfe161e0f142d0602101133f83e")  # Neither today's nor tomorrow's bit.
    assert bed.alarm == (6, 45, 4, True, 0xF8)
    write("ebfe161e0f14ffff02ffffffffc3")  # alarm_disable
    assert bed.alarm is None and notifications == []


@pytest.mark.parametrize("instant", [0, 1])
def test_clock_alarm_and_renewed_motion_on_each_usable_layout(instant: int) -> None:
    snapshot = wire_store.load(family="comfort_enhancements")
    clock = snapshot["capture"]["instants"][instant]
    utc = datetime.fromisoformat(clock["utc"]).replace(tzinfo=UTC)
    zone = ZoneInfo(clock["zone"])
    usable = 0
    for case in snapshot["scenarios"].values():
        if case["info"].get("connect_error"):
            continue
        usable += 1
        variant = case["info"]["setup"]["protocol_variant"]
        two_slots = variant in ("mc2", "mc3")
        operations, device, published = wire_contract.timeline(case, snapshot["chars"], instant)
        subscriptions = [("connect", _FFE4)]
        if "fault:link_loss" in case["commands"]:
            subscriptions.append(("reconnect:fault:link_loss", _FFE4))
        else:
            assert device == []
        assert [
            (op.command, op.characteristic) for op in operations if op.kind == "notify"
        ] == subscriptions
        assert all(kind != "position" for _, _, kind, _, _ in published)
        writes = [op for op in operations if op.kind != "notify"]
        assert operations[0] == (0, "connect", _FFE4, "notify", b"")
        writer = case["info"]["setup"]["gatt"]["properties"][_FFE9]
        assert all(op.characteristic == _FFE9 and op.kind is (writer == ["write"]) for op in writes)

        timed = [
            op for op in writes if op.command == "sync_clock" or op.command.startswith("alarm:")
        ]
        expected = {
            "sync_clock": None,
            "alarm:enabled_0645": (45, 6, 0x11, 0x33, 0xF8 if two_slots else 0xF3),
        }
        if two_slots:
            expected["alarm:memory_b"] = (0, 0, 0, 0, 0xF9)
        expected["alarm:no_wake_action"] = (9, 6, 0, 0, 0xFF)
        expected["alarm:disable"] = (0xFF,) * 5
        assert [op.command for op in timed] == list(expected)
        for op in timed:
            now = (utc + timedelta(milliseconds=op.at_ms)).astimezone(zone)
            day = now.isoweekday() % 7
            assert sum(op.payload) % 256 == 255
            if (alarm := expected[op.command]) is None:
                assert op.payload[:-1] == bytes(
                    (0xE2, 0xFE, 0x16, now.second, now.minute, now.hour, day)
                )
            else:
                minute, hour, massage_a, massage_b, memory = alarm
                passed = (hour, minute) <= (now.hour, now.minute)
                mask = 0xFF if op.command == "alarm:disable" else 2 ** ((day + passed) % 7)
                assert op.payload[:-1] == bytes(
                    (
                        0xEB,
                        0xFE,
                        0x16,
                        now.second,
                        now.minute,
                        now.hour,
                        minute,
                        hour,
                        day,
                        mask,
                        massage_a,
                        massage_b,
                        memory,
                    )
                )

        write_ms = snapshot["capture"]["write_ms"]
        tap = [op for op in writes if op.command == "back_down"]
        assert [op.payload for op in tap] == [_MOVE_DOWN] * 5 + [_RELEASE]
        assert [op.at_ms - tap[0].at_ms for op in tap] == [
            0,
            200,
            400,
            600,
            800,
            800 + write_ms + 100,
        ]

        for ending, deadline, cleanup in (
            ("expire", 2000, [_RELEASE]),
            ("stop", 1375, [_RELEASE, _RELEASE, _PRESET_STOP]),
        ):
            name = f"lease:{ending}"
            row = case["commands"][name]
            assert row["call"]["renew_after_ms"] == 700
            assert row["ended_ms"] == deadline > row["call"]["duration_ms"]
            active = [op for op in operations if op.command == name]
            held, released = active[: row["before_release"]], active[row["before_release"] :]
            assert [op.payload for op in held] == [_MOVE_DOWN] * len(range(0, deadline + 1, 200))
            assert [op.at_ms - held[0].at_ms for op in held] == list(range(0, deadline + 1, 200))
            assert [op.payload for op in released] == cleanup
            # Expiry lands at a refresh boundary and cleanup waits for that in-flight write.
            # The lease STOP helper also calls explicit STOP after cancellation cleanup.
            offsets = (
                [2000 + write_ms] if ending == "expire" else [1375 + n * write_ms for n in range(3)]
            )
            assert [op.at_ms - held[0].at_ms for op in released] == offsets
        assert [op.payload for op in operations if op.command == "preset:repeat_flat"] == [
            bytes.fromhex("e5fe160100000203"),
            _PRESET_STOP,  # cmd_FLAT_call
        ]
    assert usable == 6


@pytest.mark.parametrize("instant", [0, 1])
def test_mc2_back_refresh_disconnect_and_recovered_manual_release(instant: int) -> None:
    snapshot = wire_store.load(family="comfort_enhancements")
    case = snapshot["scenarios"]["comfort_enhancements:mc2"]
    info = case["info"]
    delta = info["second"] if instant else {}
    rows = dict(wire_contract.ordered(case["commands"], delta.get("commands", {})))
    operations, device, published = wire_contract.timeline(case, snapshot["chars"], instant)
    loss, reopen, recovered = (
        "fault:link_loss",
        "reconnect:fault:link_loss",
        "after_reconnect:back_down",
    )
    fault = rows[loss]
    assert rows["lease:stop"]["step"] < fault["step"]
    assert (fault["status"], fault["error"], fault["detail"], fault["elapsed_ms"]) == (
        "error",
        "ConnectionError",
        "Not connected to bed",
        307,
    )
    assert fault["intended"]
    start = fault["at_ms"]
    assert device == [[start + 203, f"before:{loss}", "disconnect", "-", "", "link_loss"]]
    [(interrupted, completed_at)] = delta.get("interrupted_writes", info["interrupted_writes"])
    up = bytes.fromhex("e5fe160000000105")  # cmd_head_on
    assert operations[interrupted - 2] == (start, loss, _FFE9, False, up)
    assert operations[interrupted - 1] == (start + 200, loss, _FFE9, False, up)
    assert completed_at == start + 207

    link = rows[reopen]
    assert (link["status"], link["at_ms"], link["call"]["first_handle"]) == ("ok", start + 307, 257)
    assert link["handles"] == [[258, _FFE9], [259, _FFE4]]
    assert rows[recovered]["status"] == "ok"
    assert operations[interrupted:] == [
        (start + 307, reopen, _FFE4, "notify", b""),
        *((start + 307 + t, recovered, _FFE9, False, _MOVE_DOWN) for t in range(0, 1000, 200)),
        (start + 1214, recovered, _FFE9, False, _RELEASE),
    ]
    assert [row for row in published if row[0] > start] == [
        [start + 307, 1, "state", "massage_timer", 0]
    ]


@pytest.mark.parametrize("instant", [0, 1])
def test_layout_specific_controls_and_literal_massage_cycle(instant: int) -> None:
    snapshot = wire_store.load(family="comfort_enhancements")
    for variant, axis, memory in (
        ("mc2", "both", "e5fe1620000008de"),
        ("mc3", "both", "e5fe1620000008de"),
        ("mc4", "lumbar", "e5fe1620000003e3"),
        ("mc5", "bed_height", "e5fe1620000003e3"),
    ):
        case = snapshot["scenarios"][f"comfort_enhancements:{variant}"]
        run = wire_contract.timeline(case, snapshot["chars"], instant)
        # Identical actuator words have different user-visible destinations by layout.
        for action, frame in (("open", "e5fe1600000010f6"), ("close", "e5fe1600000020e6")):
            movement = [
                op.payload.hex() for op in run.operations if op.command == f"cover:{axis}_{action}"
            ]
            assert movement == [frame] * 5 + [_RELEASE.hex()]
        assert [op.payload.hex() for op in run.operations if op.command == "memory_program_1"] == [
            memory
        ]
        if variant == "mc3":
            for name in (
                "massage_off",
                "massage_head_toggle",
                "massage_foot_toggle",
                "massage_mode_step",
            ):
                row = case["commands"][name]
                assert row["status"] == "error" and row["detail"] == "MC3 has no massage page"
                assert row["intended"] and not any(op.command == name for op in run.operations)
        else:
            level = [op.payload.hex() for op in run.operations if op.command == "massage:level_1"]
            assert level == ["e5fe1610000011e5", "e5fe1611000011e4"]
            wave = [op.payload.hex() for op in run.operations if op.command == "massage:wave_cycle"]
            assert wave == [
                "e5fe1610000022d4",
                "e5fe1610000023d3",
                "e5fe1610000020d6",
                "e5fe1611000010e5",
                "e5fe1610000010e6",
            ]


def test_wwr_probe_keeps_each_original_refusal_at_both_instants() -> None:
    snapshot = wire_store.load(family="comfort_enhancements")
    case = snapshot["scenarios"]["comfort_enhancements:props_wwr"]
    refusal = case["commands"]["connect"]["call"]["refusal"]
    assert refusal == {
        "error": "ConnectionError",
        "detail": "Comfort Enhancements requires an FFE9 characteristic with write support",
    }
    for instant in (0, 1):
        run = wire_contract.timeline(case, snapshot["chars"], instant)
        assert run.operations == run.device == []
        delta = case["info"]["second"]["commands"] if instant else {}
        rows = {**case["commands"], **delta}
        assert len(rows) == 55
        for name, row in rows.items():
            assert row["status"] == "error" and row["intended"]
            if name in {"lumbar_up", "lumbar_down", "bed_height_up", "bed_height_down"}:
                assert row["error"] == "ValueError"
                assert row["detail"] == f"This bed model has no {name.rsplit('_', 1)[0]} control"
            else:
                assert (row["error"], row["detail"]) == (refusal["error"], refusal["detail"])

    recipe = build(
        Route(
            "comfort_enhancements",
            "mc2",
            "anything",
            {
                "properties": {_FFE9: ["write-without-response"]},
            },
            {},
        )
    )
    assert recipe and recipe.bed.intended("cover:both_open", **refusal, declared=True)
    assert recipe.bed.intended("cover:invented_open", **refusal, declared=True) is None
    assert (
        recipe.bed.intended("cover:both_open", "ConnectionError", "unrelated", declared=True)
        is None
    )


@pytest.mark.parametrize("command", ["lease:expire", "alarm:enabled_0645"])
async def test_replay_detects_altered_release_and_alarm_input(command: str) -> None:
    snapshot = wire_store.load(family="comfort_enhancements")
    sid = "comfort_enhancements:mc2"
    assert await wire_snapshot.replay(snapshot, [sid], require_full=True) == {}
    case = snapshot["scenarios"][sid]
    row = case["commands"][command]
    if command == "lease:expire":
        # A valid but different STOP frame must fail controller replay.
        row["writes"][-1][3] = _PRESET_STOP.hex()
    else:
        # Replay has to use the recorded alarm input, including at the second clock.
        for alarm in (row, case["info"]["second"]["commands"][command]):
            alarm["call"]["args"][0]["alarm"]["hour"] = 7

    for instant in (0, 1):
        wire_contract.timeline(case, snapshot["chars"], instant)
    failures = await wire_snapshot.replay(snapshot, [sid], require_full=True)
    assert failures[sid].startswith(f"command {command} write ")
