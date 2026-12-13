"""Original app literals and receiver state checks for the six HHC apps."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from scripts.wire_beds.bedgear import CHARACTERISTIC, Bed
from scripts.wire_contract import Operation, Timeline, read_json, timeline
from scripts.wire_snapshot import replay

_FIXTURE = Path(__file__).parent / "fixtures" / "wire_snapshot" / "bedgear.json"


def _operations(run: Timeline, command: str) -> list[Operation]:
    return [op for op in run.operations if op.command == command]


def _writes(run: Timeline, command: str) -> list[bytes]:
    return [op.payload for op in _operations(run, command) if op.kind is False]


@pytest.mark.parametrize("instant", [0, 1])
def test_leases_stop_or_end_the_refresh_on_every_handset(instant: int) -> None:
    snapshot = read_json(_FIXTURE)
    for case in snapshot["scenarios"].values():
        info = case["info"]
        handset = info["setup"]["entry_data"]["ble_device_name"]
        app = info["bed_type"]
        refresh_only = app in {"adjustable_lift_bed", "ergobed"}
        wrapped = not refresh_only and handset[11] == "M"
        move, stop = (b"$#$KR\r", b"$#$bR\r") if wrapped else (b"$K", b"$b")
        run = timeline(case, snapshot["chars"], instant)
        # A64 and A54 prove refresh-only cleanup; the other four reports
        # trace the literal five-frame STOP helper.
        for ending, deadline in (("expire", 2000), ("stop", 1375)):
            key = f"lease:{ending}"
            row = (
                info["second"]["commands"].get(key, case["commands"][key])
                if instant
                else case["commands"][key]
            )
            operations = _operations(run, key)
            assert row["ended_ms"] == deadline
            # The original Bedgear 13 plan starts at a different virtual
            # fraction. Its last tick is submitted at the expiry boundary.
            boundary_write = ending == "expire" and app == "bedgear" and handset[8:10] == "13"
            count = 13 if ending == "stop" else 19 + int(boundary_write)
            assert row["before_release"] == count
            assert row["call"]["renew_after_ms"] == 800
            assert all(
                op.kind is False and op.characteristic == CHARACTERISTIC for op in operations
            )
            assert [op.payload for op in operations[:count]] == [move] * count
            assert [op.at_ms - row["at_ms"] for op in operations[:count]] == list(
                range(100, 100 * (count + 1), 100)
            )
            release = operations[count:]
            if refresh_only:
                assert release == []
            else:
                # The harness calls explicit stop_all after lease cleanup.
                trains = (
                    (deadline, deadline + 127)
                    if ending == "stop"
                    else (deadline + 7 * int(boundary_write),)
                )
                assert [(op.at_ms - row["at_ms"], op.payload) for op in release] == [
                    (train + offset, stop) for train in trains for offset in (0, 30, 60, 90, 120)
                ]
        assert [op.kind for op in _operations(run, "release_subscription")] == ["unnotify"]
        assert all(
            op.kind in (False, "notify", "unnotify") and op.characteristic == CHARACTERISTIC
            for op in run.operations
        )
        assert all(row[2] != "position" for row in run.published)


@pytest.mark.parametrize("instant", [0, 1])
def test_alarm_bytes_and_status_at_both_instants(instant: int) -> None:
    snapshot = read_json(_FIXTURE)
    for case in snapshot["scenarios"].values():
        if "alarm" not in case["info"]["time_controls"]:
            continue
        app = case["info"]["bed_type"]
        run = timeline(case, snapshot["chars"], instant)
        command = "alarm:enabled_0645" if app in {"bedgear", "l2motion"} else "set_alarm:1"
        # Alarm builder reports give 6+4 for Bedgear/L2/Mood/VivaSleep,
        # versus 4+6 in the ErgoBed and Lift Bed alarm vectors.
        alarm = (
            b"$#011806450000015R\r"
            if app in {"ergobed", "adjustable_lift_bed"}
            else b"$#064500011800015R\r"
        )
        assert _writes(run, command) == [b"$z", alarm]
        marker, scheduled = _operations(run, command)
        assert scheduled.at_ms - marker.at_ms == 57
        assert any(row[3:] == ["bedgear_alarm", "06:45"] for row in run.published)
        assert any(
            row[3:] == ["bedgear_alarm_strength", 1] and row[1] >= 2 for row in run.published
        )


@pytest.mark.parametrize("instant", (0, 1))
def test_moodbase_disables_at_the_reported_time_or_falls_back_to_the_request(instant: int) -> None:
    snapshot = read_json(_FIXTURE)
    for sid, initial, disabled in (
        ("moodbase:alarm", "08:15", b"$#081500001700010R\r"),
        ("moodbase:alarm:no_initial_settings", None, b"$#064500001700001R\r"),
    ):
        run = timeline(snapshot["scenarios"][sid], snapshot["chars"], instant)
        assert _writes(run, "set_alarm:0") == [b"$z", disabled]
        marker, write = _operations(run, "set_alarm:0")
        alarms = [(r[0], r[4]) for r in run.published if r[3] == "bedgear_alarm"]
        assert [value for at, value in alarms if at <= marker.at_ms][-1] == initial
        assert next(value for at, value in alarms if at > write.at_ms) == (initial or "06:45")


@pytest.mark.parametrize("instant, clock", [(0, b"$#345110000002A\r"), (1, b"$#21956110000009A\r")])
def test_startup_clock_uses_the_instant_and_product_gate(instant: int, clock: bytes) -> None:
    snapshot = read_json(_FIXTURE)
    frozen = snapshot["capture"]["instants"][instant]
    start = datetime.fromisoformat(frozen["utc"]).replace(tzinfo=UTC)
    for sid, case in snapshot["scenarios"].items():
        if case["info"]["bed_type"] not in {"ergobed", "adjustable_lift_bed"}:
            continue
        run = timeline(case, snapshot["chars"], instant)
        if "clock" in case["info"]["time_controls"]:
            assert _writes(run, "connect") == [b"$z", clock], sid
            assert [op.at_ms for op in _operations(run, "connect")] == [0, 500, 507]
        else:
            assert _writes(run, "connect") == []
        # ErgoBed's direct probe sends a clock even on the non-E handset.
        # The lift-bed app's E handset declines it before any transmission.
        if (
            case["info"]["bed_type"] == "adjustable_lift_bed"
            and "clock" not in case["info"]["time_controls"]
        ):
            assert not _writes(run, "sync_clock")
            continue
        marker, setting = _operations(run, "sync_clock")
        local = (start + timedelta(milliseconds=marker.at_ms)).astimezone(ZoneInfo(frozen["zone"]))
        body = f"{local.hour}{local.minute}{local.second}1100"
        checksum = 0
        for digit in body:
            checksum ^= int(digit)
        assert marker.payload == b"$z"
        assert setting.payload == f"$#{body}{checksum:05d}A\r".encode("ascii")


@pytest.mark.parametrize("sid", ["vivasleep", "l2motion", "l2motion:sync_unavailable"])
def test_sync_configuration_and_quick_toggle_have_distinct_gates(sid: str) -> None:
    snapshot = read_json(_FIXTURE)
    case = snapshot["scenarios"][sid]
    run = timeline(case, snapshot["chars"], 0)
    assert _writes(run, "sync:confirmed_wireless") == [b"$#330490000000013R\r"]
    assert _writes(run, "sync:confirmed_wired") == [b"$#330490000100012R\r"]
    if sid == "vivasleep":
        key = "vivasleep_sync_enabled"
        assert case["commands"]["button:vivasleep_sync_wired"]["intended"]
        assert any(row[3:] == ["vivasleep_sync_mode", "wired"] for row in run.published)
    else:
        key = "l2motion_sync"
        assert any(row[3:] == ["bedgear_sync_type", 1] for row in run.published)
    if sid == "l2motion:sync_unavailable":
        for command in (f"switch:{key}=on", f"switch:{key}=off", "sync:without_confirmation"):
            assert _writes(run, command) == []
            assert case["commands"][command]["intended"]
    else:
        assert _writes(run, f"switch:{key}=on") == [b"$#000120000000003R\r"]
        assert _writes(run, f"switch:{key}=off") == [b"$#000150000000004R\r"]


def test_vivasleep_handset_selects_motor_and_mode_eligibility() -> None:
    snapshot = read_json(_FIXTURE)
    cases = snapshot["scenarios"]
    for sid, letter in (("vivasleep:15", b"$P"), ("vivasleep:lumbar_lowercase", b"$p")):
        run = timeline(cases[sid], snapshot["chars"], 0)
        assert _writes(run, "hold_vivasleep_lumbar_up")[0] == letter
    run = timeline(cases["vivasleep:11"], snapshot["chars"], 0)
    assert _writes(run, "feet_up") == []
    assert cases["vivasleep:11"]["commands"]["feet_up"]["detail"] == (
        "This control is unavailable on the bed's layout."
    )
    for sid in ("vivasleep:lumbar_lowercase", "l2motion:flags:DMH"):
        case = cases[sid]
        assert case["commands"]["sync:handset_without_mode"]["intended"]
        assert _writes(timeline(case, snapshot["chars"], 0), "sync:handset_without_mode") == []


def test_corrupted_sync_mode_checksum_cannot_change_receiver_state() -> None:
    bed = Bed("vivasleep", "HHC0000015DE0X")

    def discard(_uuid: str, _frame: bytes) -> None:
        pass

    bed.respond("subscribe", CHARACTERISTIC, b"", 0, discard)
    bed.respond("write", CHARACTERISTIC, b"$#330490000100012R\r", 10, discard)
    assert bed.sync_mode == 1
    with pytest.raises(ValueError, match="decimal XOR"):
        bed.respond("write", CHARACTERISTIC, b"$#330490000000012R\r", 20, discard)
    assert bed.sync_mode == 1
    with pytest.raises(ValueError, match="has no arrow"):
        Bed("vivasleep", "HHC0000011DE0X", characteristic=CHARACTERISTIC).respond(
            "write",
            CHARACTERISTIC,
            b"$M",
            50,
            discard,
        )


def test_receiver_quiets_on_release_or_when_refresh_stops() -> None:
    def discard(_uuid: str, _frame: bytes) -> None:
        pass

    explicit = Bed("l2motion", "HHC0000015DE0X")
    refresh = Bed("ergobed", "HHC0000097DE0X")
    for bed in (explicit, refresh):
        bed.respond("subscribe", CHARACTERISTIC, b"", 0, discard)
        bed.respond("write", CHARACTERISTIC, b"$K", 100, discard)
        bed.respond("write", CHARACTERISTIC, b"$K", 200, discard)
    explicit.respond("write", CHARACTERISTIC, b"$b", 225, discard)
    assert explicit.active_motion is None
    refresh.respond("before", "-", b"", 225, discard)
    assert refresh.active_motion == ("K", 350)
    refresh.respond("before", "-", b"", 351, discard)
    assert refresh.active_motion is None


def test_custom_tone_is_a_positive_counterpart_to_the_old_probes() -> None:
    snapshot = read_json(_FIXTURE)
    for case in snapshot["scenarios"].values():
        info = case["info"]
        if info["bed_type"] in {"ergobed", "adjustable_lift_bed"}:
            continue
        if info["setup"]["entry_data"]["ble_device_name"][11] != "M":
            continue
        run = timeline(case, snapshot["chars"], 0)
        assert _writes(run, "number:custom_tone")[-4:] == [
            b"$#T00\rR\r",
            b"$#T22\rR\r",
            b"$#B00\rR\r",
            b"$#B22\rR\r",
        ]


@pytest.mark.asyncio
async def test_changed_l2motion_bind_notification_breaks_saved_exchange() -> None:
    snapshot = read_json(_FIXTURE)
    case = snapshot["scenarios"]["l2motion"]
    assert await replay(snapshot, ["l2motion"]) == {}
    for row in case["info"]["device"]:
        data = bytes.fromhex(row[4])
        if b" 00066 " in data:
            row[4] = data.replace(b" 00066 ", b" 00000 ", 1).hex()
            break
    else:
        pytest.fail("missing bind report")
    assert "l2motion" in await replay(snapshot, ["l2motion"])
