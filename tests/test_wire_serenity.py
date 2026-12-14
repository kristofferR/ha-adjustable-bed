"""App-specific OKIN Bedding controls, save handling, local clocks and alarms."""

import asyncio
from collections import defaultdict
from datetime import datetime, timedelta
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_store
from scripts import wire_snapshot as wire
from scripts.wire_beds.serenity import Bedding
from tests.okin_nframe_vectors import FROZEN_FRAMES, RESTFUL_FRAMES
from tests.rize_remedy_ii_vectors import VECTORS

TX = "62741525-52f9-8864-b1ab-3b3a8d65950b"
RX = "62741625-52f9-8864-b1ab-3b3a8d65950b"
MODEL = "00002a24-0000-1000-8000-00805f9b34fb"
MAKER = "00002a29-0000-1000-8000-00805f9b34fb"
FAULT = "fault:link_loss"
RECONNECT = "reconnect:fault:link_loss"
STOP = "0c02000000000000000000000000"
HEAD = "0c02000000010000000000000000"
TIMER = "0c02000002000000000000000000"
Z230 = "zseries_z230"
Z280 = "zseries_z280"
RIZE = "rize_remedy_ii"
JOBS = {"jobs_mode1", "jobs_mode2"}
SID = {
    "customatic_zseries": Z230,
    "customatic_zseries:z280": Z280,
    "jobs": "jobs_mode1",
    "jobs:mode1": "jobs_mode1",
    "jobs:mode2": "jobs_mode2",
    RIZE: RIZE,
    "tranquil": "tranquil",
    **{
        app + suffix: app
        for app in ("serenity", "restful")
        for suffix in ("", ":props_write", ":props_wwr")
    },
}
type Writes = dict[str, list[tuple[int, str]]]


def _controls(profile: str) -> dict[str, str]:
    """Report key names in HA spelling. Restful's four saves are buttons only."""
    if profile == RIZE:
        return dict(VECTORS)
    if profile == "restful":
        return {name: literal.replace(" ", "") for _, name, literal in RESTFUL_FRAMES}
    primary = {
        "head_up": 1,
        "head_down": 2,
        "foot_up": 4,
        "foot_down": 8,
        "flat": 0x08000000,
        "anti_snore": 0x8000,
        "zero_g": 0x1000,
        "save_zero_g": 0x08001000,
        "memory_1": 0x10000,
        "save_memory_1": 0x08010000,
        "stop": 0,
    }
    if profile != Z230:
        primary.update(memory_2=0x40000, save_memory_2=0x08040000)
    if profile != "tranquil":
        primary.update(tv=0x4000, save_tv=0x08004000)
    if profile in JOBS:
        primary.update(lounge=0x2000, save_lounge=0x08002000)
        primary["incline"] = primary.pop("tv")
        primary["save_incline"] = primary.pop("save_tv")
        # JobsAI V18–27. Wave 4 is in the second word only.
        other = {
            "massage_on": "0c02000000000000010000000000",
            "massage_off": "0c02020000000200000000000000",
            "massage_intensity_up": "0c02000008000000000000000000",
            "massage_intensity_down": "0c02008000000000000000000000",
            "wave_1": "0c02000800000008000000000000",
            "wave_2": "0c02001000000010000000000000",
            "wave_3": "0c02002000000020000000000000",
            "wave_4": "0c02000000000000020000000000",
            "smb_on": "0c02004000000000000000000000",
            "smb_off": "0c02020000000000000000000000",
        }
    else:
        primary.update(
            light_toggle=0x20000,
            massage_toggle=0x100,
            massage_timer_cycle=0x200,
            massage_mode_cycle=0x10000000,
        )
        other = {}
        if profile != Z230:
            primary.update(massage_head_cycle=0x800, massage_foot_cycle=0x400)
        if profile == Z230:
            primary.update(head_foot_up=5, head_foot_down=10, massage_intensity_cycle=0xC00)
        elif profile == Z280:
            primary.update(selector_5_up=0x10, selector_5_down=0x20)
        else:
            primary.update(
                selector_4_up=0x10,
                selector_4_down=0x20,
                selector_5_up=0x40,
                selector_5_down=0x80,
                massage_off=0x02000000,
            )
            if profile == "tranquil":
                primary.update(lounge=0x2000, save_lounge=0x08002000)
            else:
                primary.update(leisure=0x2000)
            other = {
                "light_on": "0c02000000000000004000000000",
                "light_off": "0c02000000000000008000000000",
                "wave_1": "0c02000000000008000000000000",
                "wave_2": "0c02000000000010000000000000",
                "wave_3": "0c02000000000020000000000000",
            }
    return {key: f"0c02{value:08x}0000000000000000" for key, value in primary.items()} | other


def _press(frame: str, count: int, release: int, interval: int = 100) -> list[tuple[int, str]]:
    return [*((i * interval, frame) for i in range(count)), (release, STOP), (release + 100, STOP)]


def _check_controls(profile: str, rows: dict, writes: Writes) -> None:
    controls = _controls(profile)
    # The report's Glory vectors combine the two pages. Never count the
    # inherited Z-230 probes toward the Z-280 selector coverage.
    frozen = FROZEN_FRAMES[profile]
    if profile in (Z230, Z280):
        assert set(_controls(Z230).values()) | set(_controls(Z280).values()) == frozen
        assert len(controls) == (20 if profile == Z230 else 23)
    else:
        assert set(controls.values()) == frozen
    live = {
        frame
        for name, stream in writes.items()
        for _, frame in stream
        if frame.startswith("0c02")
        and not (profile == Z230 and name in {"lumbar_up", "lumbar_down"})
    }
    assert live == set(controls.values())
    holds = {
        f"hold_{key}": frame
        for key, frame in controls.items()
        if key != "stop" and not (profile == "restful" and key.startswith("save_"))
    }
    assert {name for name in rows if name.startswith("hold_")} == holds.keys()
    interval = 200 if profile in JOBS else 100
    for name, frame in holds.items():
        assert rows[name]["call"]["expect"] == "supported"
        assert writes[name] == _press(frame, 1000 // interval, 1100, interval), name
    assert writes["stop_all"] == [(100, STOP), (200, STOP)]
    if profile in JOBS:
        assert writes["lease:expire"] == _press(HEAD, 10, 2100, 200)
        assert writes["lease:stop"] == _press(HEAD, 7, 1475, 200)
    else:
        assert writes["lease:expire"] == _press(HEAD, 21, 2107)
        # Only Restful and JobsAI deduplicate this explicit STOP after cleanup.
        second = [] if profile == "restful" else [(1682, STOP), (1782, STOP)]
        assert writes["lease:stop"] == _press(HEAD, 14, 1475) + second
    for name, end in (("lease:expire", 2000), ("lease:stop", 1375)):
        assert rows[name]["call"]["renew_after_ms"] == 800 and rows[name]["ended_ms"] == end

    if profile == RIZE:
        for slot, key in enumerate(("zero_g", "incline", "lounge"), 1):
            assert writes[f"memory_recall_{slot}"] == _press(controls[key], 5, 600)
            assert writes[f"memory_program_{slot}"] == _press(controls[f"save_{key}"], 5, 600)
        assert writes["after_reconnect:save"] == writes["memory_program_1"]
        assert writes[FAULT] == [(0, HEAD)]
        assert rows[FAULT]["intended"] and rows[FAULT]["error"] == "ConnectionError"
        assert rows[FAULT]["detail"] == "Rize Remedy II command session ended"
        assert rows[RECONNECT]["at_ms"] == rows[FAULT]["at_ms"] + 300
        assert rows[RECONNECT]["handles"] == [[258, TX], [259, RX], [261, MODEL]]
    elif profile == "jobs_mode2":
        assert writes[FAULT] == [(0, HEAD)]
        assert rows[FAULT]["intended"] and rows[FAULT]["error"] == "BedNotConnectedError"
        assert (
            rows[FAULT]["detail"]
            == "The bed is not connected. Check that it is powered on and in range, then try again."
        )
        assert rows[RECONNECT]["at_ms"] == rows[FAULT]["at_ms"] + 400
        assert rows[RECONNECT]["handles"] == [[258, RX], [259, TX], [261, MODEL]]
        assert rows["alarm:wake_readback"]["at_ms"] == rows[RECONNECT]["at_ms"] + 1207
    elif profile == "restful":
        for button, save in (
            ("program_memory_1", "memory_1"),
            ("program_memory_2", "memory_2"),
            ("restful_save_zero_g", "zero_g"),
            ("restful_save_tv", "tv"),
        ):
            assert writes[f"button:{button}"] == _press(controls[f"save_{save}"], 50, 5100)
    if profile in JOBS or profile == RIZE:
        assert writes["preset_incline"] == _press(
            "0c02000040000000000000000000", 3 if profile in JOBS else 5, 600, interval
        )
    elif profile == "tranquil":
        assert writes["preset_lounge"] == _press("0c02000020000000000000000000", 5, 600)


def _check_probes(profile: str, rows: dict, writes: Writes) -> None:
    errors: dict[str, str] = {}
    if profile in JOBS:
        errors["preset_tv"] = "Unknown JobsAI action"
        for name in ("lights_on", "lights_off", "lights_toggle"):
            errors[name] = "Command is not reachable in the JobsAI app"
    elif profile == RIZE:
        errors["preset_tv"] = "Unknown Rize Remedy II control"
    elif profile in (Z230, Z280):
        label = "Z-230" if profile == Z230 else "Z-280"
        for name in (
            "lights_on",
            "lights_off",
            "preset_lounge",
            "preset_reading",
            "massage_off",
            "massage_intensity_down",
        ):
            errors[name] = f"Command is not reachable in the {label} app"
        if profile == Z280:
            errors["massage_intensity_up"] = "Command is not reachable in the Z-280 app"
        else:
            errors["sync_clock"] = (
                "Could not read the manufacturer string that enables Z-Series alarms; try again"
            )
    elif profile in ("serenity", "tranquil"):
        for direction in ("up", "down"):
            errors[f"massage_intensity_{direction}"] = (
                f"Command is not reachable in the {profile.title()} app"
            )
        if profile == "tranquil":
            errors["preset_tv"] = "Unknown Tranquil action"
            errors["preset_incline"] = "Command is not reachable in the Tranquil app"
    for name, detail in errors.items():
        row = rows[name]
        assert row["error"] == "ValueError" and row["detail"] == detail and row["intended"]
        assert "expect" not in row["call"] and name not in writes

    if profile in JOBS or profile in (Z230, Z280):
        assert not any(name.startswith(("cover:lumbar", "hold_lumbar")) for name in rows)
        for direction, selector in (
            ("up", "0c02000000100000000000000000"),
            ("down", "0c02000000200000000000000000"),
        ):
            name = f"lumbar_{direction}"
            row = rows[name]
            assert "expect" not in row["call"] and row["call"]["method"] == f"move_{name}"
            if profile in JOBS:
                # An internal lookup fails only on the undeclared inherited probes.
                assert row["status"] == "error" and row["error"] == "RuntimeError"
                assert row["detail"] == "coroutine raised StopIteration" and row["intended"]
                assert row["writes"] == [] and name not in writes
                errors[name] = row["detail"]
                for axis in ("head", "foot"):
                    assert rows[f"hold_{axis}_{direction}"]["status"] == "ok"
            else:
                assert row["status"] == "ok" and writes[name] == _press(selector, 10, 1007)
                active = "head_foot" if profile == Z230 else "selector_5"
                button = f"button:zseries_{active}_{direction}"
                assert rows[button]["call"]["expect"] == "supported"
                assert writes[button] == writes[f"hold_{active}_{direction}"]
                if profile == Z230:
                    assert f"hold_selector_5_{direction}" not in rows
    assert {
        name for name, row in rows.items() if row["status"] == "error" and name != FAULT
    } == errors.keys()


def _check_time(profile: str, instant: int, rows: dict, writes: Writes) -> dict[str, str]:
    """Return expected reply records keyed by the command that queries them."""
    # Friday in UTC, Thursday morning in Kathmandu (Wednesday evening UTC).
    local = (datetime(2026, 1, 2, 3, 4, 5), datetime(2026, 7, 16, 2, 19, 56))[instant]
    today = ("20", "10")[instant]

    def clock(name: str, offset: int = 0) -> str:
        now = local + timedelta(milliseconds=rows[name]["at_ms"] + offset)
        return bytes(
            (7, 6, 26, now.month, now.day, (5, 4)[instant], now.hour, now.minute, now.second)
        ).hex()

    expected: Writes = {}
    replies = {}
    if profile in JOBS:
        expected["connect"] = [(1200, clock("connect", 1200))]
        if profile == "jobs_mode2":
            expected[RECONNECT] = [(1200, clock(RECONNECT, 1200))]
        expected["sync_clock"] = [(0, clock("sync_clock"))]
        auto = "0c" if profile == "jobs_mode1" else "07"
        # V29, V30, V31 and V33. No weekday selection uses today without
        # the weekly flag. Query the other channel after writing each slot.
        sleep = "0705be09161e000100"
        memory = "070782080800000100"
        for name, frame, query in (
            ("alarm:sleep", sleep, "00c0"),
            ("alarm:wake", f"0707ff{auto}0800000100", "00d0"),
            ("alarm:wake_once", f"0707{today}{auto}092d000100", "00d0"),
            ("alarm:wake_memory", memory, "00d0"),
            ("alarm:sleep_off", "070500000000000000", "00c0"),
        ):
            expected[name] = [(0, frame), (507, query)]
            replies[name] = ("000c0000" if query == "00c0" else "000d0000") + frame[4:]
        for name, query, reply in (
            ("button:jobs_query_sleep", "00c0", "000c000000000000000000"),
            ("button:jobs_query_wake", "00d0", "000d000000000000000000"),
            ("alarm:sleep_readback", "00c0", "000c0000be09161e000100"),
            ("alarm:wake_readback", "00d0", "000d000082080800000100"),
        ):
            expected[name] = [(0, query)]
            replies[name] = reply
    elif profile in (Z230, Z280):
        sync = "clock:after_refresh" if profile == Z230 else "sync_clock"
        expected[sync] = [(0, clock(sync)), (507, "00c0"), (814, "00c0")]
        replies[sync] = "000c0000000000000000" + ("03" if profile == Z230 else "00")
        # 02:45 has passed only in the first capture. Glory C28 rolls forward
        # to Saturday there. C27 uses today and C29 retains selection 1.
        for name, frame in (
            ("alarm:memory", ("07054002022d000101", "07051002022d000101")[instant]),
            ("alarm:massage", f"0705{today}01072d000101"),
            ("alarm:off", "070500000000000001"),
        ):
            expected[name] = [(0, clock(name)), (7, frame), (514, "00c0"), (821, "00c0")]
            replies[name] = "000c0000" + frame[4:-2] + "03"
    assert {
        name: stream for name, stream in writes.items() if not stream[0][1].startswith("0c02")
    } == expected
    return replies


def _alarm_publications(profile: str, reply: str, name: str) -> dict[str, object]:
    data = bytes.fromhex(reply)
    if profile in JOBS:
        prefix = "jobs_sleep" if data[1] == 12 else "jobs_wake"
        alarm_type = data[5]
        enabled = "enabled"
    else:
        prefix = "zseries_alarm"
        # Off retains the previously selected massage type in the parser.
        alarm_type = {"alarm:memory": 17, "alarm:massage": 9, "alarm:off": 9}.get(name, 0)
        enabled = "on"
    return {
        f"{prefix}_type": alarm_type,
        f"{prefix}_repeat": int.from_bytes(data[4:5], signed=True),
        f"{prefix}_hour": data[6],
        f"{prefix}_minute": data[7],
        f"{prefix}_{enabled}": data[9] == 1,
    }


def _check_feedback(
    profile: str, rows: dict, trace: wire_contract.Timeline, alarms: dict[str, str]
) -> None:
    jobs = profile in JOBS
    prefix = "jobs" if jobs else "zseries" if profile in (Z230, Z280) else profile
    info_uuid = MODEL if profile == RIZE or jobs else MAKER
    info_value = "Demo Base" if info_uuid == MODEL else "CST14" if profile == Z280 else "CST13"
    saves = {
        "0c02080020000000000000000000": 3,
        "0c02080100000000000000000000": 4,
        "0c02080010000000000000000000": 5,
        "0c02080040000000000000000000": 6,
        "0c02080400000000000000000000": 8,
    }
    ack = "rize_remedy_ii_save_acknowledged"
    device = []
    published = []
    timer = 0
    status = 0
    subscription = 0
    suppressed = set()

    def state(at: int, fields: dict[str, object]) -> None:
        published.extend([at, len(device), "state", key, value] for key, value in fields.items())

    for index, op in enumerate(trace.operations, 1):
        name, at = op.command, op.at_ms
        frame = op.payload.hex()
        first = at == rows[name]["at_ms"]
        if op.kind == "notify":
            if name == RECONNECT:
                subscription += 1
            if profile == RIZE:
                state(at, {ack: None})
        elif op.kind == "read":
            if profile == Z230 and name in ("connect", "sync_clock"):
                device.append(
                    [at, index, "read_error", MAKER, "", "Manufacturer temporarily unavailable"]
                )
            else:
                device.append([at, index, "value", info_uuid, info_value.encode().hex()])
                if info_uuid == MAKER and profile != "restful":
                    state(at, {f"{prefix}_manufacturer": info_value})
        elif name == FAULT:
            device.append([at + 50, "before:fault:link_loss", "disconnect", "-", "", "link_loss"])
            if profile == RIZE:
                state(at + 50, {ack: None})
        elif frame in ("00c0", "00d0"):
            reply = alarms[name]
            device.append([at + 7, index, "notify", RX, reply, subscription])
            state(at + 7, _alarm_publications(profile, reply, name))
        elif first and frame == TIMER:
            timer += 1
            status = timer
            device.append([at + 7, index, "notify", RX, "00" * 10 + f"{timer:02x}", 0])
            state(
                at + 7,
                {
                    f"{prefix}_status_code": timer,
                    f"{prefix}_massage_timer_code": timer,
                    f"{prefix}_massage_timer_minutes": timer * 10,
                },
            )
        elif first and frame in saves:
            code = saves[frame]
            if profile == RIZE:
                state(at, {ack: None})
                for reply in ("000000000000a000000080", "000000000000a000000001"):
                    device.append([at + 7, index, "notify", RX, reply, subscription])
                state(at + 7, {ack: code})
            else:
                status = 0 if status == -1 else -1
                device.append(
                    [at + 7, index, "notify", RX, "00" * 10 + ("ff" if status else "00"), 0]
                )
                if profile == "restful":
                    # Byte 10 changes during a save but confirms neither a timer nor a saved slot.
                    suppressed.add(code)
                    continue
                state(
                    at + 7,
                    {
                        "jobs_status" if jobs else f"{prefix}_status_code": status,
                        "jobs_save_event" if jobs else f"{prefix}_save_event_code": code,
                    },
                )
    assert trace.device == device
    if profile == "restful":
        assert suppressed == {4, 5, 6, 8}
    assert wire_contract.same_json([row for row in trace.published if row[2] == "state"], published)
    diagnostics = {row[3]: row[4] for row in trace.published if row[2] == "diagnostic"}
    assert diagnostics["cst_profile"] == profile
    if profile == RIZE:
        assert (
            diagnostics["save_pending_code"] is None and diagnostics["save_ack_ambiguous"] is False
        )
    else:
        assert diagnostics["cst_motors"] == (
            ["head", "feet", "lumbar"] if profile == "restful" else ["head", "feet"]
        )
    if profile in (Z230, Z280):
        assert diagnostics["alarm_available"] is True
    assert timer == (0 if jobs or profile == RIZE else 3)


@pytest.mark.parametrize(("sid", "profile"), SID.items())
@pytest.mark.parametrize("instant", [0, 1])
def test_bedding_wire(sid: str, profile: str, instant: int) -> None:
    snapshot = wire_store.load(family="serenity")
    case = snapshot["scenarios"][sid]
    wire_store.require_full(case)
    info = case["info"]
    assert info["setup"]["pair_primary"] is None
    modes = ["write", "write-without-response"]
    if profile == RIZE or sid.endswith("props_write"):
        modes = ["write"]
    elif sid.endswith("props_wwr"):
        modes = ["write-without-response"]
    assert info["setup"]["gatt"]["properties"][TX] == modes
    if profile in JOBS or profile == Z280:
        assert info["time_controls"] == ["clock", "alarm"]
    else:
        assert info["time_controls"] == (["alarm"] if profile == Z230 else [])
    overlay = info["second"] if instant else {}
    rows = dict(wire_contract.ordered(case["commands"], overlay.get("commands", {})))
    trace = wire_contract.timeline(case, snapshot["chars"], instant)
    interrupted = dict(overlay.get("interrupted_writes", info.get("interrupted_writes", [])))
    writes = defaultdict(list)
    other = []
    for index, op in enumerate(trace.operations, 1):
        offset = op.at_ms - rows[op.command]["at_ms"]
        if op.kind in ("notify", "read"):
            other.append((op.command, offset, op.kind, op.characteristic))
            continue
        assert op.characteristic == TX and op.kind is ("write" in modes)
        if index in interrupted:
            # Some bounded presses start another refresh exactly at timeout.
            # The controller cancels that write before it reaches the receiver.
            assert interrupted[index] == op.at_ms
            assert writes[op.command][-1] == (offset - 100, op.payload.hex())
            assert trace.operations[index] == wire_contract.Operation(
                op.at_ms + 100, op.command, TX, op.kind, bytes.fromhex(STOP)
            )
            continue
        writes[op.command].append((offset, op.payload.hex()))
    uuid = MODEL if profile == RIZE or profile in JOBS else MAKER
    setup = [("connect", 0, "notify", RX), ("connect", 1000, "read", uuid)]
    if profile in (RIZE, "jobs_mode2"):
        setup.extend([(RECONNECT, 0, "notify", RX), (RECONNECT, 1000, "read", MODEL)])
    elif profile == Z230:
        setup.append(("sync_clock", 0, "read", MAKER))
    if profile in ("serenity", "tranquil", Z230, Z280):
        prefix = "zseries" if profile in (Z230, Z280) else profile
        setup.append((f"button:{prefix}_refresh_manufacturer", 0, "read", MAKER))
    assert other == setup
    _check_controls(profile, rows, writes)
    _check_probes(profile, rows, writes)
    alarms = _check_time(profile, instant, rows, writes)
    _check_feedback(profile, rows, trace, alarms)


def test_rejects_a_missing_release_before_an_unrelated_action() -> None:
    bed = Bedding("rize_remedy_ii")
    notify = Mock()
    bed.respond("subscribe", RX, b"", 0, notify)
    with pytest.raises(ValueError, match="Unexpected"):
        bed.respond("write", TX, bytes.fromhex(TIMER), 1000, notify)
    bed.respond("write", TX, bytes.fromhex(HEAD), 1100, notify)
    for at in (1200, 1300):
        with pytest.raises(ValueError, match="Missing neutral pair"):
            bed.respond("before", "-", b"", at, notify)
        bed.respond("write", TX, bytes.fromhex(STOP), at, notify)
    bed.respond("before", "-", b"", 1400, notify)
    notify.assert_not_called()


def test_alarm_gate_and_mode_are_not_inferred_from_shared_gatt() -> None:
    notify = Mock()
    for profile, maker in (("z280", "cst14"), ("serenity", "CST13"), ("tranquil", "CST14")):
        bed = Bedding(profile, manufacturer=maker)
        bed.respond("subscribe", RX, b"", 0, notify)
        bed.respond("read", MAKER, b"", 1000, notify)
        with pytest.raises(ValueError, match="Unexpected"):
            bed.respond("write", TX, bytes.fromhex("00c0"), 1100, notify)
    jobs = Bedding("mode2")
    jobs.respond("subscribe", RX, b"", 0, notify)
    with pytest.raises(ValueError, match="JobsAI"):
        jobs.respond("write", TX, bytes.fromhex("0707ff0c0800000100"), 1200, notify)
    # JobsAI V32 can only be written by mode 2.
    jobs.respond("write", TX, bytes.fromhex("07070207092d000100"), 1200, notify)
    jobs.respond("write", TX, bytes.fromhex("00d0"), 1700, notify)
    notify.assert_called_once_with(RX, bytes.fromhex("000d00000207092d000100"))


def test_replay_detects_wrong_ack_stale_alarm_and_changed_selector() -> None:
    snapshot = wire_store.load(family="serenity")
    ids = [RIZE, "jobs:mode2", "customatic_zseries:z280"]
    rize, jobs, z280 = (snapshot["scenarios"][sid] for sid in ids)
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire.replay(snapshot, ids, require_full=True)) == {}
        rize["info"]["device"][2][4] = "000000000000a100000001"
        # Return the earlier weekly automatic wake record on the new subscription.
        jobs["info"]["device"][-1][4] = "000d0000ff070800000100"
        z280["commands"]["hold_selector_5_up"]["writes"][0][3] = "0c02000000400000000000000000"
        failures = runner.run(wire.replay(snapshot, ids, require_full=True))
    assert "published" in failures[RIZE] and "published" in failures[ids[1]]
    assert "command hold_selector_5_up write" in failures[ids[2]]
