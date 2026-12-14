"""Original app literals and receiver state checks for the six HHC apps."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from scripts import wire_store
from scripts.wire_beds.bedgear import Bed
from scripts.wire_contract import Operation, Timeline, timeline
from scripts.wire_snapshot import replay

CHARACTERISTIC = "0000ffe1-0000-1000-8000-00805f9b34fb"
_LAST = "12345678-ffe1-4000-8000-123456789abc"
_MULTI = "bedgear:wrapped_zero"


@pytest.fixture(scope="module")
def snapshot() -> dict:
    return wire_store.load(family="bedgear")


def _operations(run: Timeline, command: str) -> list[Operation]:
    return [op for op in run.operations if op.command == command]


def _writes(run: Timeline, command: str) -> list[bytes]:
    return [op.payload for op in _operations(run, command) if op.kind is False]


def _feedback(run: Timeline, command: str) -> tuple[list[str], list[list[object]]]:
    """Follow the final write's ordinal through both fragments to the published update."""
    trigger = max(i for i, op in enumerate(run.operations, 1) if op.command == command)
    op = run.operations[trigger - 1]
    replies = [(i, row) for i, row in enumerate(run.device, 1) if row[1] == trigger]
    (first, head), (last, tail) = replies
    assert last == first + 1 and head[5] == tail[5]
    assert head[:4] == tail[:4] == [op.at_ms + 7, trigger, "notify", op.characteristic]
    raw = bytes.fromhex(head[4] + tail[4])
    assert raw.startswith(b"$") and raw.endswith(b"\r")
    fields = raw[1:].removesuffix(b"R\r").removesuffix(b"\r").decode("ascii").split(" ")
    published = [row[3:] for row in run.published if row[:3] == [tail[0], last, "state"]]
    return fields, published


@pytest.mark.parametrize("instant", [0, 1])
def test_leases_stop_or_end_the_refresh_on_every_handset(snapshot: dict, instant: int) -> None:
    for sid, case in snapshot["scenarios"].items():
        wire_store.require_full(case)
        info = case["info"]
        handset = info["setup"]["entry_data"]["ble_device_name"]
        app = info["bed_type"]
        refresh_only = app in {"adjustable_lift_bed", "ergobed"}
        wrapped = not refresh_only and handset[11] == "M"
        move, stop = (b"$#$KR\r", b"$#$bR\r") if wrapped else (b"$K", b"$b")
        run = timeline(case, snapshot["chars"], instant)
        targets = [CHARACTERISTIC, _LAST] if sid == _MULTI else [CHARACTERISTIC]
        assert [(op.kind, op.characteristic) for op in _operations(run, "connect") if op.kind] == [
            ("notify", uuid) for uuid in targets
        ]
        assert [
            (op.kind, op.characteristic) for op in _operations(run, "release_subscription")
        ] == [("unnotify", uuid) for uuid in targets]
        assert all(
            op.kind is False and op.characteristic == targets[-1]
            for op in run.operations
            if op.kind not in {"notify", "unnotify"}
        ), sid
        assert all(row[2] != "position" for row in run.published)
        assert all(row[3] == targets[-1] for row in run.device if row[2] == "notify")
        for ending, deadline in (("expire", 2000), ("stop", 1375)):
            key = f"lease:{ending}"
            overlay = info["second"]["commands"] if instant else {}
            row = overlay.get(key, case["commands"][key])
            assert row["ended_ms"] == deadline
            assert (row["call"]["duration_ms"], row["call"]["renew_after_ms"]) == (1200, 800)
            # On this route the final timer tick lands exactly at expiry.
            boundary = ending == "expire" and sid == "bedgear:13"
            count = 13 if ending == "stop" else 19 + int(boundary)
            assert row["before_release"] == count, sid
            expected = [(tick * 100, move) for tick in range(1, count + 1)]
            if not refresh_only:
                # STOP reuses the interrupted hold's cleanup. Only one train is sent.
                release = deadline + (7 if boundary else 0)
                expected.extend((release + dt, stop) for dt in (0, 30, 60, 90, 120))
            assert [
                (op.at_ms - row["at_ms"], op.payload) for op in _operations(run, key)
            ] == expected, sid


@pytest.mark.parametrize("instant", [0, 1])
def test_alarm_bytes_and_status_at_both_instants(snapshot: dict, instant: int) -> None:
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
        fields, values = _feedback(run, command)
        indices = (11, 12, 14) if app == "bedgear" else (8, 9, 11)
        assert len(fields) == 75
        assert [fields[i] for i in indices] == ["06", "45", "1"]
        assert ["bedgear_alarm", "06:45"] in values
        assert ["bedgear_alarm_strength", 1] in values


@pytest.mark.parametrize("instant", (0, 1))
def test_moodbase_disables_at_the_reported_time_or_falls_back_to_the_request(
    snapshot: dict, instant: int
) -> None:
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
def test_startup_clock_uses_the_instant_and_product_gate(
    snapshot: dict, instant: int, clock: bytes
) -> None:
    frozen = snapshot["capture"]["instants"][instant]
    start = datetime.fromisoformat(frozen["utc"]).replace(tzinfo=UTC)
    for sid, case in snapshot["scenarios"].items():
        if case["info"]["bed_type"] not in {"ergobed", "adjustable_lift_bed"}:
            continue
        run = timeline(case, snapshot["chars"], instant)
        handset = case["info"]["setup"]["entry_data"]["ble_device_name"]
        alarm = handset[11] == "E"
        automatic = alarm if case["info"]["bed_type"] == "ergobed" else not alarm
        assert ("clock" in case["info"]["time_controls"]) == automatic
        assert ("alarm" in case["info"]["time_controls"]) == alarm
        if automatic:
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


@pytest.mark.parametrize(
    "sid, key, packet",
    [
        ("bedgear:flags:DE0", "alarm:0000_0", b"$#000000001700006R\r"),
        ("bedgear:flags:DE0", "alarm:0830_2", b"$#083000021900001R\r"),
        ("moodbase:alarm", "alarm:0730_0", b"$#073000001700002R\r"),
        ("ergobed", "alarm:2345_2", b"$#021923450000010R\r"),
        ("adjustable_lift_bed:mood_alarm", "alarm:2359_2", b"$#021923590000007R\r"),
        ("l2motion:flags:DE0", "alarm:0630_1", b"$#063000011800013R\r"),
        ("vivasleep", "alarm:2359_2", b"$#235900021900007R\r"),
    ],
)
def test_app_alarm_vectors(snapshot: dict, sid: str, key: str, packet: bytes) -> None:
    run = timeline(snapshot["scenarios"][sid], snapshot["chars"], 0)
    assert _writes(run, key) == [b"$z", packet]
    time, strength = key.removeprefix("alarm:").split("_")
    _, values = _feedback(run, key)
    assert ["bedgear_alarm", f"{time[:2]}:{time[2:]}"] in values
    assert ["bedgear_alarm_strength", int(strength)] in values


@pytest.mark.parametrize(
    "sid,command,stride",
    [
        ("bedgear", "light:rgb", 107),
        (_MULTI, "light:rgb", 107),
        ("l2motion", "light:rgb", 107),
        ("vivasleep", "light_color", 107),
        ("ergobed", "light_color", 57),
        ("adjustable_lift_bed:mood_alarm", "light_color", 57),
        ("moodbase:rgb", "light:threshold", 107),
    ],
)
def test_rgb_channel_order_marker_and_publication(
    snapshot: dict, sid: str, command: str, stride: int
) -> None:
    case = snapshot["scenarios"][sid]
    run = timeline(case, snapshot["chars"], 0)
    if sid in {"bedgear", _MULTI}:
        channels = [b"$#003150012000004R\r", b"$#003160003000007R\r", b"$#003170012000006R\r"]
        raw, state = ["120", "30", "120"], ["bedgear_rgb", "255,63,255"]
    elif sid == "moodbase:rgb":
        channels = [b"$#000100031500006R\r", b"$#000300031600007R\r", b"$#000300031700006R\r"]
        raw, state = ["10", "30", "30"], ["bedgear_rgb", "21,63,63"]
    else:
        channels = [b"$#003150012000004R\r", b"$#003160006000002R\r", b"$#003170000000005R\r"]
        raw, state = ["120", "60", "0"], ["bedgear_rgb", "255,127,0"]
    expected = (
        channels
        if sid in {_MULTI, "moodbase:rgb"}
        else [frame for channel in channels for frame in (b"$z", channel)]
    )
    start = case["commands"][command]["at_ms"]
    assert [(op.at_ms - start, op.payload) for op in _operations(run, command)] == [
        (i * stride, frame) for i, frame in enumerate(expected)
    ]
    fields, values = _feedback(run, command)
    if sid in {"vivasleep", "ergobed", "adjustable_lift_bed:mood_alarm"}:
        assert len(fields) == 75 and fields[28:31] == raw
        if sid == "vivasleep":
            # The new color becomes visible in the next sample on this route.
            fields, values = _feedback(run, "light_timer_Off")
            assert fields[28:31] == raw
            assert ["under_bed_lights_rgb", [255, 128, 0]] in values
        else:
            assert ["under_bed_lights_rgb", [255, 127, 0]] in values
    else:
        assert len(fields) == 44 and fields[18:21] == raw
        assert state in values


@pytest.mark.parametrize(
    "sid, command, frames, value",
    [
        ("bedgear", "light:timer_10", [b"$z", b"$#003190001000010R\r"], 10),
        ("moodbase:rgb", "light:timer_90", [b"$#000900031900002R\r"], 90),
        ("ergobed", "light:timer_120", [b"$z", b"$#003190012000008R\r"], 120),
        (
            "adjustable_lift_bed",
            "number:adjustable_lift_bed_light_timer=540",
            [b"$z", b"$#003190054000010R\r"],
            540,
        ),
    ],
)
def test_timer_opcode_and_report_position(
    snapshot: dict, sid: str, command: str, frames: list[bytes], value: int
) -> None:
    run = timeline(snapshot["scenarios"][sid], snapshot["chars"], 0)
    assert _writes(run, command) == frames
    fields, values = _feedback(run, command)
    if sid in {"ergobed", "adjustable_lift_bed"}:
        assert fields[54] == str(value)
        assert ["ergobed_light_timer", value] in values
    else:
        assert fields[30] == str(value)
        assert ["bedgear_light_minutes", value] in values


@pytest.mark.parametrize(
    "sid", ["bedgear", "vivasleep", "moodbase", "l2motion", "l2motion:sync_unavailable"]
)
def test_sync_configuration_and_quick_toggle_have_distinct_gates(snapshot: dict, sid: str) -> None:
    case = snapshot["scenarios"][sid]
    run = timeline(case, snapshot["chars"], 0)
    denied = []
    if sid == "moodbase":
        mode = "select:moodbase_sync_mode="
        toggle = "switch:moodbase_sync_enabled="
        denied.append("sync:already_bound")
    else:
        mode = "sync:confirmed_"
        if sid == "bedgear":
            toggle = "sync:toggle_"
            denied.append("sync:without_confirmation")
        elif sid == "vivasleep":
            toggle = "switch:vivasleep_sync_enabled="
            denied.extend(("button:vivasleep_sync_wireless", "button:vivasleep_sync_wired"))
        else:
            toggle = "switch:l2motion_sync="
    assert _writes(run, mode + "wireless") == [b"$#330490000000013R\r"]
    assert _writes(run, mode + "wired") == [b"$#330490000100012R\r"]
    fields, values = _feedback(run, mode + "wired")
    assert len(fields) == 39 and fields[24] == "1"
    if sid in {"moodbase", "vivasleep"}:
        assert [f"{sid}_sync_mode", "wired"] in values
    else:
        assert ["bedgear_sync_type", 1] in values
    if sid == "l2motion:sync_unavailable":
        assert fields[27] == "00000" and ["bedgear_sync_state", "unavailable"] in values
        denied.extend((toggle + "on", toggle + "off", "sync:without_confirmation"))
    else:
        assert _writes(run, toggle + "on") == [b"$#000120000000003R\r"]
        assert _writes(run, toggle + "off") == [b"$#000150000000004R\r"]
        for action, token, state in (("on", "00065", "active"), ("off", "00066", "inactive")):
            fields, values = _feedback(run, toggle + action)
            assert fields[27] == token
            if sid == "vivasleep":
                assert ["vivasleep_sync_enabled", action == "on"] in values
            else:
                assert ["bedgear_sync_state", state] in values
    for key in denied:
        assert case["commands"][key]["intended"]
        assert not _operations(run, key)


def test_matching_services_and_link_loss_during_a_refresh(snapshot: dict) -> None:
    case = snapshot["scenarios"][_MULTI]
    fault = case["commands"]["fault:link_loss"]
    reconnect = case["commands"]["reconnect:fault:link_loss"]
    start = fault["at_ms"]
    assert fault["intended"]
    assert reconnect["call"]["first_handle"] == 257
    assert reconnect["handles"] == [
        [258, CHARACTERISTIC],
        [260, _LAST],
        [262, "12345678-ffe1-4000-8000-123456789def"],
    ]
    for instant in (0, 1):
        run = timeline(case, snapshot["chars"], instant)
        first, interrupted = _operations(run, "fault:link_loss")
        assert [first.at_ms, interrupted.at_ms] == [start, start + 100]
        assert first.payload == interrupted.payload == b"$#$KR\r"
        ordinal = run.operations.index(interrupted) + 1
        assert case["info"]["interrupted_writes"] == [[ordinal, start + 107]]
        assert [
            start + 103,
            "before:fault:link_loss",
            "disconnect",
            "-",
            "",
            "link_loss",
        ] in run.device
        assert [
            (op.at_ms, op.kind, op.characteristic)
            for op in _operations(run, "reconnect:fault:link_loss")
        ] == [(start + 107, "notify", uuid) for uuid in (CHARACTERISTIC, _LAST)]
        assert _writes(run, "probe:after_reconnect") == [b"$#$KR\r"] * 5 + [b"$#$bR\r"] * 5


def test_handset_letters_and_short_release_order(snapshot: dict) -> None:
    cases = snapshot["scenarios"]
    for sid, command, writes in (
        ("vivasleep:15", "hold_vivasleep_lumbar_up", [b"$P"] * 10 + [b"$b"] * 5),
        ("vivasleep:lumbar_lowercase", "hold_vivasleep_lumbar_up", [b"$p"] * 10 + [b"$b"] * 5),
        ("bedgear:flags:DMH", "hold_bedgear_lumbar_up", [b"$#$pR\r"] * 10 + [b"$#$bR\r"] * 5),
        ("moodbase:extra_lowercase", "hold_moodbase_neck_up", [b"$p"] * 10 + [b"$b"] * 5),
        ("adjustable_lift_bed", "tilt_up", [b"$p"] * 10),
        ("bedgear", "memory:save_recall", [b"$a", b"$V"]),
        ("bedgear:E1", "memory:save_snore", [b"$W"]),
        ("moodbase:vibration", "number:moodbase_vibration=22", [b"$#V22\r"]),
        ("moodbase:wrapped_vibration", "number:moodbase_vibration=22", [b"$#V22\rR\r"]),
    ):
        assert _writes(timeline(cases[sid], snapshot["chars"], 0), command) == writes, sid
    # A1: zero-panel Q refreshes twice before a short release repeats Q three times.
    case = cases["l2motion"]
    key = "tilt:short_down"
    start = case["commands"][key]["at_ms"]
    run = timeline(case, snapshot["chars"], 0)
    assert [(op.at_ms - start, op.payload) for op in _operations(run, key)] == [
        (ms, b"$Q") for ms in (100, 200, 250, 350, 450)
    ]
    for sid, control in (
        ("vivasleep:11", "feet_up"),
        ("vivasleep:lumbar_lowercase", "sync:handset_without_mode"),
        ("l2motion:flags:DMH", "sync:handset_without_mode"),
    ):
        assert cases[sid]["commands"][control]["intended"]
        assert not _operations(timeline(cases[sid], snapshot["chars"], 0), control)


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
    head = Bed("vivasleep", "HHC0000011DE0X")
    with pytest.raises(ValueError, match="write target"):
        head.respond("write", CHARACTERISTIC, b"$K", 30, discard)
    head.respond("subscribe", CHARACTERISTIC, b"", 40, discard)
    with pytest.raises(ValueError, match="has no button"):
        head.respond("write", CHARACTERISTIC, b"$M", 50, discard)
    with pytest.raises(ValueError, match="missing"):
        head.respond("write", CHARACTERISTIC, b"$#003150012000004R\r", 60, discard)
    assert head.rgb == [0, 0, 0]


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


@pytest.mark.parametrize("instant", [0, 1])
def test_mixer_requires_custom_mode_on_every_music_page(snapshot: dict, instant: int) -> None:
    for case in snapshot["scenarios"].values():
        info = case["info"]
        app = info["bed_type"]
        if app in {"ergobed", "adjustable_lift_bed"}:
            continue
        if info["setup"]["entry_data"]["ble_device_name"][11] != "M":
            continue
        run = timeline(case, snapshot["chars"], instant)
        rows = {**case["commands"], **(info["second"]["commands"] if instant else {})}
        entertainment = f"select:{app}_sound_mode=entertainment"
        volume = b"$#M11\r" if app == "l2motion" else b"$#M00\r"
        assert _writes(run, entertainment) == [volume + b"$#T15\r$#B19\r$#V17\rR\r"]
        # There must be no intervening mode change before the four refusals.
        assert [
            op.command
            for op in run.operations
            if op.payload.startswith(b"$#M") and b"$#T" in op.payload
        ][-2:] == [entertainment, "number:custom_tone"]
        for channel in ("treble", "bass"):
            for value in (0, 22):
                name = f"number:{app}_{channel}={value}"
                row = rows[name]
                assert (
                    rows[entertainment]["step"] < row["step"] < rows["number:custom_tone"]["step"]
                )
                assert row["intended"] and not _operations(run, name)
                assert row["detail"] == "Treble and bass change only in the Custom sound mode."
        assert _writes(run, "number:custom_tone") == [
            b"$#M22\r$#T11\r$#B11\r$#V11\rR\r",
            b"$#T00\rR\r",
            b"$#T22\rR\r",
            b"$#B00\rR\r",
            b"$#B22\rR\r",
        ]


def test_intent_does_not_excuse_an_available_control_or_changed_failure() -> None:
    detail = "This control is unavailable on the bed's layout."
    head = Bed("vivasleep", "HHC0000011DE0X")
    both = Bed("vivasleep", "HHC0000015DE0X")
    assert head.intended("feet_up", "ServiceValidationError", detail, declared=False)
    assert not both.intended("feet_up", "ServiceValidationError", detail, declared=False)
    assert not head.intended("feet_up", "ServiceValidationError", detail, declared=True)
    assert not head.intended("feet_up", "ValueError", detail, declared=False)
    assert not head.intended("feet_up", "ServiceValidationError", "different", declared=False)


@pytest.mark.asyncio
async def test_changed_bind_and_alarm_replies_break_saved_exchanges() -> None:
    # Use a fresh copy so mutations cannot affect the shared fixture.
    saved = wire_store.load(family="bedgear")
    selected = ["l2motion", "moodbase:alarm"]
    assert await replay(saved, selected) == {}
    for sid, old, new in (
        ("l2motion", b" 00066 ", b" 00000 "),
        ("moodbase:alarm", b" 08 15 ", b" 07 15 "),
    ):
        initial = saved["scenarios"][sid]["info"]["device"][0]
        data = bytes.fromhex(initial[4])
        assert old in data
        initial[4] = data.replace(old, new, 1).hex()
    failures = await replay(saved, selected)
    assert "switch:l2motion_sync=on" in failures["l2motion"]
    assert "set_alarm:0 write 1" in failures["moodbase:alarm"]
