"""Symphony Sleep Sense 2.8.0 literals, route gates and stateful readback."""

from collections import defaultdict
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock
from zoneinfo import ZoneInfo

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Bed, Route
from scripts.wire_beds.symphony import build
from scripts.wire_contract import Operation, Timeline

_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_FFE9 = "0000ffe9-0000-1000-8000-00805f9b34fb"
_FIRMWARE = "00002a26-0000-1000-8000-00805f9b34fb"
_PROTOCOL = "00002a27-0000-1000-8000-00805f9b34fb"
_CONFIRM = "2a000005810901ffff00002225124b"
_LIGHT, _SONIC, _SNORE = "2a0000048100", "2a0000068100", "2a0000078100"
_P2_STOP = ("aa000001010400000000", "aa0000010200")
_SILENT = "symphony:12:9:missing_status"
_MIXED = "symphony:13:8"

# V01–V16. Hold cleanup precedes the independent STOP button's cleanup.
_P1 = ("e6fe16010000000004", ("e6fe16000000000005",), 300)
_P2 = ("aa000001010401000000", _P2_STOP, 0)
_P3 = ("05020000000100", ("05020000000000",), 100)
_MOTION = {
    "symphony": _P1,
    "symphony:0:3": _P3,
    "symphony:10:6": ("05020000000101", ("05020000000001",), 100),
    "symphony:10:6:right": ("05020000000102", ("05020000000002",), 100),
    "symphony:12:9": _P2,
    _SILENT: _P2,
    "symphony:13:4": _P1,
    _MIXED: _P2,
    "symphony:15:4": ("e6fe161000000001f4", ("e6fe16000000000104",), 100),
    "symphony:15:4:right": ("e6fe164000000002c3", ("e6fe16000000000203",), 100),
    "symphony:20:7": _P3,
}

# AL01, AL04, AL05 and AV01. The AL06/07 layout carries a distinct peer at 21:05.
_WAVE_ALARM = ("2a000003810101", "aa0000030207013e0501071e00", "aa000003020701000000000000", 5)
_ALARMS = {
    "symphony": (
        "e180039b",
        "ed8003071e3e1100000000000000001b",
        "ed80030000000000000000000000008f",
        17,
    ),
    "symphony:0:3": ("00c0", "07053e05071e000101", "070500000000000000", 5),
    "symphony:10:6": ("00c0", "07053e05071e000101", "070500000000000001", 5),
    "symphony:10:6:right": ("00c0", "07053e08071e000102", "070500000000000002", 8),
    "symphony:12:9": _WAVE_ALARM,
    _SILENT: _WAVE_ALARM,
    "symphony:13:4": _WAVE_ALARM,
    _MIXED: _WAVE_ALARM,
    "symphony:15:4": (
        "e180039b",
        "ed800300000000071e3e111505c10d33",
        "ed800300000000000000001505c10da7",
        17,
    ),
    "symphony:15:4:right": (
        "e180039b",
        "ed8003000000001505c10d071e3e1133",
        "ed8003000000001505c10d00000000a7",
        17,
    ),
    "symphony:20:7": ("00c0", "07053e09071e000101", "070500000000000000", 9),
}


@pytest.fixture(scope="module")
def snapshot() -> dict:
    return wire_store.load(family="symphony")


def _bed(sid: str) -> Bed:
    case, layout = wire_inputs.case(sid)
    recipe = build(
        Route(
            case.bed_type,
            case.protocol_variant,
            "arbitrary label",
            layout,
            case.entry_data,
            case.receiver_options,
        )
    )
    assert recipe is not None
    return recipe.bed


def _run(snapshot: dict, sid: str, instant: int) -> tuple[dict, Timeline]:
    case = snapshot["scenarios"][sid]
    delta = case["info"]["second"]["commands"] if instant else {}
    rows = dict(wire_contract.ordered(case["commands"], delta))
    return rows, wire_contract.timeline(case, snapshot["chars"], instant)


def _writes(stream: Timeline) -> dict[str, list[str]]:
    grouped: dict[str, list[str]] = defaultdict(list)
    for op in stream.operations:
        if isinstance(op.kind, bool):
            grouped[op.command].append(op.payload.hex())
    return grouped


def _readback(stream: Timeline, command: str, key: str) -> list:
    # Exclude local optimistic changes and unsubscribe resets at the same instant.
    return [
        value
        for at, ordinal, kind, field, value in stream.published
        if kind == "state"
        and field == f"symphony_{key}"
        and ordinal
        and value is not None
        and (event := stream.device[ordinal - 1])[2] == "notify"
        and event[0] == at
        and stream.operations[event[1] - 1].command == command
    ]


def _clock(capture: dict, op: Operation, driver: int) -> list[str]:
    """Calendar vectors C01, C04 and C05 at the actual local write time."""
    start = datetime.fromisoformat(capture["utc"]).replace(tzinfo=UTC)
    at = (start + timedelta(milliseconds=op.at_ms)).astimezone(ZoneInfo(capture["zone"]))
    hour = bytes((at.hour, at.minute, at.second))
    if driver == 1:
        body = bytes.fromhex("e78001") + bytes((at.year - 1900, at.month - 1, at.day)) + hour
        return [(body + bytes(((255 - sum(body)) & 255,))).hex()] * 2
    prefix = bytes.fromhex("aa0000030107" if driver == 2 else "0704")
    date = bytes(
        (at.year - 2000, at.month if driver == 2 else at.month - 1, at.day, at.isoweekday())
    )
    return [(prefix + date + hour).hex()]


@pytest.mark.parametrize("instant", (0, 1))
def test_selector6_layouts_and_rtg_p1_use_the_clock_of_each_exchange(snapshot: dict, instant: int):
    expected_products = {0, 1, 2, 3, 4, 5, 6, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17}
    seen = set()
    capture = snapshot["capture"]["instants"][instant]
    for sid in snapshot["scenarios"]:
        parts = sid.split(":")
        if len(parts) < 3 or not parts[1].isdigit():
            continue
        product, selector = map(int, parts[1:3])
        if not (selector == 6 and product in expected_products or selector == 4 and product in (16, 17)):
            continue
        seen.add((product, selector))
        _, stream = _run(snapshot, sid, instant)
        sync_driver = 3 if selector == 6 else 1
        for key in ("connect", "sync_clock", "button:symphony_alarm_refresh", "alarm:enable_local", "alarm:disable_local"):
            fixed_page_clock = product in (12, 13) and key not in ("connect", "sync_clock")
            driver = 2 if fixed_page_clock else sync_driver
            prefix = {1: "e78001", 2: "aa0000030107", 3: "0704"}[driver]
            submissions = [op for op in stream.operations if op.command == key and op.payload.hex().startswith(prefix)]
            assert submissions, (sid, key)
            assert [op.payload.hex() for op in submissions] == _clock(capture, submissions[0], driver)
    assert seen == {(product, 6) for product in expected_products} | {(16, 4), (17, 4)}


@pytest.mark.parametrize("sid", _MOTION)
@pytest.mark.parametrize("instant", (0, 1))
def test_discovery_clock_and_status_triggers(snapshot: dict, sid: str, instant: int) -> None:
    info = snapshot["scenarios"][sid]["info"]
    _, stream = _run(snapshot, sid, instant)
    assert info["receiver"] == "model" and not info.get("gaps")
    assert info["time_controls"] == ["clock", "alarm"]
    assert not any(row[2] == "position" for row in stream.published)
    writer = _FFE9 if sid == _MIXED else _TX
    for op in stream.operations:
        if isinstance(op.kind, bool):
            assert op.kind is True and op.characteristic == writer
    assert [op.characteristic for op in stream.operations if op.kind == "unnotify"] == [_RX]
    assert stream.published[-1][-1] is None
    capture = snapshot["capture"]["instants"][instant]
    driver = 1 if _MOTION[sid][0].startswith("e6") else 2 if _MOTION[sid] == _P2 else 3
    writes = _writes(stream)
    clock = next(op for op in stream.operations if op.command == "sync_clock")
    assert writes["sync_clock"] == _clock(capture, clock, driver)
    connections = ["connect", "reconnect:fault:link_loss"] if sid == _MIXED else ["connect"]
    for name in connections:
        startup = [op for op in stream.operations if op.command == name]
        first = [(_RX, "notify", "")]
        if driver == 2:
            first.append((writer, True, _CONFIRM))
        first.extend([(_FIRMWARE, "read", ""), (_PROTOCOL, "read", "")])
        assert [
            (op.characteristic, op.kind, op.payload.hex()) for op in startup[: len(first)]
        ] == first
        expected = _clock(capture, startup[len(first)], driver)
        expected += {1: ["e6fe16000000000005"], 2: [_SNORE, _SONIC], 3: ["00b0"]}[driver]
        if sid.startswith("symphony:10:6"):
            expected.append("00b0")
        if _ALARMS[sid] == _WAVE_ALARM:
            expected.append(_LIGHT)
        assert writes[name] == ([_CONFIRM] if driver == 2 else []) + expected + [_ALARMS[sid][0]]
    for i, event in enumerate(stream.device, 1):
        at, trigger, kind, uuid, value, *_ = event
        if kind == "disconnect":
            continue
        request = stream.operations[trigger - 1]
        if kind == "value":
            field, literal = {
                _FIRMWARE: ("firmware", "1.1.0"),
                _PROTOCOL: ("protocol", "SENSOR_VOICE"),
            }[uuid]
            assert (
                request.kind == "read"
                and request.characteristic == uuid
                and value == literal.encode().hex()
            )
            assert [at, i, "state", f"symphony_{field}", literal] in stream.published
            continue
        assert (at, kind, uuid) == (request.at_ms + 7, "notify", _RX)
        assert (
            request.payload.hex()
            == {
                "2a000003": "2a000003810101",
                "2a000004": _LIGHT,
                "2a000006": _SONIC,
                "2a000007": _SNORE,
                "a50b0000": "00b0",
                "f4fe1600": "e6fe16000000000005",
                "a50c0e00": _ALARMS[sid][0],
                "ed800300": "e180039b",
            }[value[:8]]
        )


@pytest.mark.parametrize("sid", _MOTION)
@pytest.mark.parametrize("instant", (0, 1))
def test_renewal_stop_and_local_child_gate(snapshot: dict, sid: str, instant: int) -> None:
    rows, stream = _run(snapshot, sid, instant)
    writes = _writes(stream)
    move, release, lag = _MOTION[sid]
    # The elevation's own zero frames are due at once, the page's STOP after its delay.
    stop = [*(_P2_STOP if sid == "symphony:13:4" else ()), *release]
    for name, ended in (("lease:expire", 2000), ("lease:stop", 1375)):
        lease = rows[name]
        assert (lease["status"], lease["ended_ms"], lease["before_release"]) == ("ok", ended, 1)
        assert lease["call"]["mode"] == "latched"
        assert (lease["call"]["duration_ms"], lease["call"]["renew_after_ms"]) == (1200, 800)
        ops = [op for op in stream.operations if op.command == name]
        assert writes[name] == [move, *release] + (stop if name == "lease:stop" else [])
        assert ops[1].at_ms - ops[0].at_ms == ended + lag
    assert rows["child:reject_motion"]["intended"]
    assert not any(
        writes[name] for name in ("child:enable", "child:reject_motion", "child:disable")
    )
    assert writes["child:stop"] == stop
    assert writes["child:restored"] == [move, *release]
    assert [
        (r[0], r[4])
        for r in stream.published
        if r[3] == "symphony_child_mode"
        and rows["child:enable"]["at_ms"] <= r[0] <= rows["child:disable"]["at_ms"]
    ] == [(rows["child:enable"]["at_ms"], "on"), (rows["child:disable"]["at_ms"], "off")]


@pytest.mark.parametrize(
    ("sid", "setting", "expected"),
    [
        ("symphony:12:9", "aa000003020701000501071e00", "2a000003810701000501071e00"),
        ("symphony:0:3", "07050005071e000101", "a50c0e000005071e0001"),
    ],
)
async def test_alarm_enable_is_independent_of_week_mask(
    sid: str, setting: str, expected: str
) -> None:
    scenario, layout = wire_inputs.case(sid)
    clock = wire_snapshot.FakeClock()
    with wire_snapshot.virtual_time(clock):
        recorder = wire_snapshot.Recorder(clock)
        scenario, client = wire_snapshot.capture_client(scenario, recorder, layout)
        controller = await wire_snapshot._build(scenario, client)
        await controller.start_notify()
        try:
            for frame in (setting, _ALARMS[sid][0]):
                await client.write_gatt_char(_TX, bytes.fromhex(frame), response=True)
            assert [event[2:5] for event in recorder.device] == [["notify", _RX, expected]]
            fields = {key: value for _, index, _, key, value in recorder.published if index == 1}
            assert fields["symphony_alarm_enabled"] is True
            assert fields["symphony_alarm_week"] == 0
        finally:
            await controller.stop_notify()


@pytest.mark.parametrize("sid", _ALARMS)
@pytest.mark.parametrize("instant", (0, 1))
def test_alarm_programs_the_selected_side_and_preserves_the_peer(
    snapshot: dict, sid: str, instant: int
) -> None:
    rows, stream = _run(snapshot, sid, instant)
    capture = snapshot["capture"]["instants"][instant]
    query, enable, disable, mode = _ALARMS[sid]
    driver = {"e180039b": 1, "2a000003810101": 2, "00c0": 3}[query]
    split = sid.startswith(("symphony:10:", "symphony:15:"))
    for name, setting in (("alarm:enable_local", enable), ("alarm:disable_local", disable)):
        ops = [op for op in stream.operations if op.command == name]
        clocks = _clock(capture, ops[0], driver)
        entry = [query] if driver == 2 else [query, query]
        assert rows[name]["step_starts"][1][1] == len(clocks) + len(entry)
        if sid == "symphony:13:4" and setting == disable:
            assert rows[name]["intended"]
            assert [op.payload.hex() for op in ops] == [*clocks, *entry]
            assert not _readback(stream, name, "alarm_enabled")
            continue
        if sid.startswith("symphony:10:6"):
            mutation = [setting, query, *([query] if setting == enable else [])]
            at = len(clocks) + len(entry)
            assert ops[at + 1].at_ms - ops[at].at_ms == 300
        elif driver == 2:
            mutation = [setting, query]
        else:
            mutation = [setting, setting, query]
            assert ops[-2].at_ms - ops[-3].at_ms == 307
        assert [op.payload.hex() for op in ops] == [*clocks, *entry, *mutation]
        if sid == "symphony:13:4":
            assert not _readback(stream, name, "alarm_enabled")
            continue
        assert _readback(stream, name, "alarm_enabled")[-1] is (setting == enable)
        if split:
            peer = "left" if sid.endswith(":right") else "right"
            for field, value in (("enabled", True), ("week", 193), ("hour", 21), ("minute", 5)):
                assert _readback(stream, name, f"alarm_{field}_{peer}") == [value] * (
                    4 if sid.startswith("symphony:10:6") and setting == enable else 3
                )
    if sid == "symphony:13:4":
        return
    for key, value in (("week", 62), ("mode", mode), ("hour", 7), ("minute", 30)):
        assert _readback(stream, "alarm:enable_local", f"alarm_{key}")[-1] == value
    if sid.startswith("symphony:10:"):
        conflict = rows["alarm:reject_same_time"]
        assert conflict["status"] == "error" and conflict["intended"]
        assert _writes(stream)["alarm:reject_same_time"][-2:] == [query, query]
        assert len(_writes(stream)["alarm:reject_same_time"]) == conflict["step_starts"][1][1]


@pytest.mark.parametrize("instant", (0, 1))
def test_split_masks_and_massage_are_sided_independently(snapshot: dict, instant: int) -> None:
    # Left/right head levels start at 2/3. The fixed P1 foot helper has no side.
    for sid, combined, press, levels in (
        ("symphony:10:6", "05020000000501", "05020000080001", (3, 3)),
        ("symphony:10:6:right", "05020000000502", "05020000040002", (2, 2)),
        ("symphony:15:4", "e6fe161400000001f0", "e6fe160008000001fc", (3, 3)),
        ("symphony:15:4:right", "e6fe164400000002bf", "e6fe160008000002fb", (2, 4)),
    ):
        _, stream = _run(snapshot, sid, instant)
        writes = _writes(stream)
        assert writes["hold_head_foot_up"] == [combined, *_MOTION[sid][1]]
        name = "button:symphony_massage_head_strength"
        if sid.startswith("symphony:15:"):
            query = "e6fe16000000000005"
            assert writes["button:symphony_massage_foot_strength"] == ["e6fe16000400000001", query]
            assert writes[name] == [press, query]
        else:
            assert writes[name] == [press, "00b0", "00b0"]
        for side, initial, changed in zip(("left", "right"), (2, 3), levels, strict=True):
            key = f"head_strength_{side}"
            assert _readback(stream, "connect", key) == [initial]
            assert _readback(stream, name, key) == [changed]
    for sid, status in (
        ("symphony", "f4fe1600000000000000000305000000000000020003"),
        ("symphony:15:4", "f4fe1600000000000000000305070000000000020003"),
        ("symphony:0:3", "a50b000002580302040000000000000000"),
    ):
        _, stream = _run(snapshot, sid, instant)
        assert next(r[4] for r in stream.device if r[2] == "notify") == status
        assert _readback(stream, "connect", "massage_timer_minutes") == [20]
        assert _readback(stream, "connect", "massage_running") == [True]


@pytest.mark.parametrize("instant", (0, 1))
def test_soundwave_fixed_pages_and_cached_light_companion(snapshot: dict, instant: int) -> None:
    for sid in ("symphony:12:9", "symphony:13:4", _MIXED):
        rows, stream = _run(snapshot, sid, instant)
        writes = _writes(stream)
        assert writes["memory_recall_1"] == ["aa000001030105"]
        assert writes["memory_program_1"] == ["aa000001050125"]
        if sid != "symphony:12:9":
            page_stop = _P1[1] if sid == "symphony:13:4" else ()
            assert writes["cover:elevation_open"] == [
                "aa000001010400010000", *_P2_STOP, *page_stop
            ]
            assert writes["hold_neck_up"] == (
                ["e6fe161000000000f5", "e6fe16000000000005"]
                if sid == "symphony:13:4"
                else ["aa000001010410000000", *_P2_STOP]
            )
        green = "select:symphony_light_color=green"
        if sid == "symphony:13:4":
            assert rows[green]["intended"] and not writes[green]
            assert not _readback(stream, "connect", "light_on")
            continue
        assert writes[green] == [_LIGHT, "aa000004010502050000003c", _LIGHT]
        assert _readback(stream, green, "light_color_name")[-1] == "green"
        assert _readback(stream, green, "light_brightness")[-1] == 60
        assert _readback(stream, "switch:symphony_light=off", "light_on")[-1] is False
        # A dark companion color is clamped to white on the next brightness change.
        for brightness, key in ((20, "aa0000040105020100000014"), (80, "aa0000040105020100000050")):
            name = f"number:symphony_light_brightness={brightness}"
            assert writes[name] == [_LIGHT, key, _LIGHT]
            assert _readback(stream, name, "light_brightness")[-1] == brightness
    _, hilo = _run(snapshot, "symphony:20:7", instant)
    assert _writes(hilo)["preset_tv"] == ["05020000400000", "05020000000000"]
    assert _writes(hilo)["button:symphony_save_tv"] == ["05020004400000", "05020000000000"]


@pytest.mark.parametrize("instant", (0, 1))
def test_sonic_cycles_and_bed_speaker_feedback(snapshot: dict, instant: int) -> None:
    for sid in ("symphony:12:9", _MIXED):
        _, stream = _run(snapshot, sid, instant)
        writes = _writes(stream)
        for action, setting, key, before, after in (
            ("head_strength", "aa0000060203000108", "head_strength", 2, 3),
            ("foot_strength", "aa0000060203000208", "foot_strength", 2, 3),
            ("wave_next", "aa00000603020004", "massage_wave", 3, 4),
            ("timer", "aa0000060b0400010807", "massage_timer_minutes", 20, 30),
        ):
            name = f"button:symphony_massage_{action}"
            assert writes[name] == [_SONIC, setting, _SONIC]
            assert _readback(stream, name, key) == [before, after]
        assert writes["massage:restart"] == [
            frame
            for setting in ("aa0000060203000104", "aa0000060b0400015802", "aa0000060b040001b004")
            for frame in (_SONIC, setting, _SONIC)
        ]
        assert _readback(stream, "massage:restart", "massage_timer_minutes") == [
            0,
            0,
            0,
            10,
            10,
            20,
        ]
        for key, literal in (
            ("previous_track", "aa0000060a020005"),
            ("play_pause", "aa0000060a020007"),
            ("next_track", "aa0000060a020006"),
        ):
            assert writes[f"button:symphony_{key}"] == [literal]
        reset = [op for op in stream.operations if op.command == "button:symphony_reset_speaker"]
        assert [op.payload.hex() for op in reset] == ["aa00000609020001"] * 17
        assert [b.at_ms - a.at_ms for a, b in zip(reset, reset[1:], strict=False)] == [250] * 16
        assert writes["speaker:volume"] == ["aa00000604020009", _SONIC]
        assert _readback(stream, "speaker:volume", "speaker_volume") == [9]
        for level, command, mute in (
            (0, "aa0000060d020000", "aa00000609020002"),
            (15, "aa0000060d02000f", "aa00000609020003"),
        ):
            name = f"number:symphony_prompt_volume={level}"
            assert writes[name] == [command, mute, _SONIC]
            assert _readback(stream, name, "prompt_volume") == [level]
        snore = "aa00000701080102010600000000" if sid == _MIXED else "aa00000701080102030100000000"
        assert writes["snore:enable"] == [snore, _SNORE]
        assert writes["snore:disable"] == ["aa00000701080002000000000000", _SNORE]
        assert _readback(stream, "snore:enable", "anti_snore_strength") == [
            1 if sid == _MIXED else 3
        ]
        assert _readback(stream, "snore:disable", "anti_snore") == [False]
        if sid != _MIXED:
            assert _readback(stream, "switch:symphony_privacy=on", "privacy")[-1] is True
            assert writes["switch:symphony_privacy=off"] == ["aa000007020100", _SNORE, _SONIC]


@pytest.mark.parametrize("instant", (0, 1))
def test_silence_only_blocks_controls_requiring_a_fresh_report(
    snapshot: dict, instant: int
) -> None:
    rows, stream = _run(snapshot, _SILENT, instant)
    writes = _writes(stream)
    healthy, _ = _run(snapshot, "symphony:12:9", instant)
    assert not any(r[4].startswith(("2a000004", "2a000006")) for r in stream.device)
    denials = {k for k, r in rows.items() if r.get("intended") and writes[k]}
    assert len(denials) == 18
    assert "switch:symphony_light=off" in denials
    for name in denials:
        assert healthy[name]["status"] == "ok"
        assert writes[name] == [_LIGHT if "light" in name else _SONIC]
        assert rows[name]["status"] == (
            "timeout" if "prompt_" in name else "error"
        )
    assert writes["light:explicit"] == ["aa0000040105020700000050", _LIGHT]
    for sid in (_SILENT, "symphony:12:9"):
        bed = _bed(sid)
        assert (
            bed.intended("number:symphony_prompt_volume=15", "timeout", "", declared=True) is None
        )
        assert (
            bed.intended(
                "memory_program_1",
                "ValueError",
                "This product has no requested recall/save action",
                declared=False,
            )
            is None
        )


@pytest.mark.parametrize("instant", (0, 1))
def test_fifth_motor_drops_with_the_session_and_uses_fresh_handles(
    snapshot: dict, instant: int
) -> None:
    rows, stream = _run(snapshot, _MIXED, instant)
    writes = _writes(stream)
    reconnect = "reconnect:fault:link_loss"
    assert writes["fault:link_loss"] == ["aa000001010400010000"]
    fault = rows["fault:link_loss"]
    assert fault["intended"] and fault["error"] == "BedNotConnectedError"
    lost = rows["fault:link_loss"]["at_ms"] + 155
    assert [lost, "before:fault:link_loss", "disconnect", "-", "", "link_loss"] in stream.device
    assert rows[reconnect]["at_ms"] > lost and [263, _FFE9] in rows[reconnect]["handles"]
    assert _readback(stream, reconnect, "prompt_volume") == [15]
    assert _readback(stream, reconnect, "light_brightness") == [80]
    assert writes["motion:reconnected"] == ["aa000001010400020000", *_P2_STOP]


def test_refusal_and_receiver_boundaries(snapshot: dict) -> None:
    refused = snapshot["scenarios"]["symphony:unknown_selector"]
    assert wire_contract.verified_selection_refusal(refused)
    assert not refused["commands"] and not refused["info"]["device"]
    notify = Mock()
    for sid, wrong, move, release in (
        ("symphony:10:6", "05020000001001", "05020000004001", "05020000000001"),
        ("symphony:15:4:right", "e6fe161000000001f4", "e6fe164000000002c3", "e6fe16000000000203"),
    ):
        bed = _bed(sid)
        bed.respond("subscribe", _RX, b"", 0, notify)
        with pytest.raises(ValueError, match="unknown Symphony legacy|driver or side"):
            bed.respond("write", _TX, bytes.fromhex(wrong), 0, notify)
        bed.respond("write", _TX, bytes.fromhex(move), 0, notify)
        with pytest.raises(ValueError, match="without full STOP"):
            bed.respond("before", "-", b"", 100, notify)
        bed.respond("write", _TX, bytes.fromhex(release), 100, notify)
        bed.respond("before", "-", b"", 107, notify)
    bed = _bed("symphony:20:7")
    bed.respond("subscribe", _RX, b"", 0, notify)
    with pytest.raises(ValueError, match="unknown Symphony legacy"):
        bed.respond("write", _TX, bytes.fromhex("05020004000000"), 0, notify)
    bed = _bed("symphony:15:4:right")
    bed.respond("subscribe", _RX, b"", 0, notify)
    with pytest.raises(ValueError, match="checksum"):
        bed.respond("write", _TX, bytes.fromhex("e6fe164000000002c4"), 110, notify)
    # AL06 has a valid checksum but overwrites this fixture's left-side schedule.
    with pytest.raises(ValueError, match="other side"):
        bed.respond("write", _TX, bytes.fromhex("ed800300000000071e3e11000000001b"), 120, notify)
    bed = _bed(_MIXED)
    bed.respond("subscribe", _RX, b"", 0, notify)
    with pytest.raises(ValueError, match="unexpected Symphony write"):
        bed.respond("write", _TX, bytes.fromhex("aa000001010401000000"), 0, notify)
    bed.respond("write", _FFE9, bytes.fromhex("aa000001010401000000"), 0, notify)
    bed.respond("write", _FFE9, bytes.fromhex(_P2_STOP[0]), 100, notify)
    with pytest.raises(ValueError, match="without full STOP"):
        bed.respond("before", "-", b"", 107, notify)
    with pytest.raises(ValueError, match="followed by command STOP"):
        bed.respond("write", _FFE9, bytes.fromhex(_LIGHT), 107, notify)
    bed.respond("write", _FFE9, bytes.fromhex(_P2_STOP[1]), 107, notify)
    bed.respond("before", "-", b"", 114, notify)
    notify.assert_not_called()


async def test_replay_detects_stale_feedback_after_alarm_programming() -> None:
    data = wire_store.load(family="symphony")
    sid = "symphony:12:9"
    assert await wire_snapshot.replay(data, [sid], require_full=True) == {}
    events = data["scenarios"][sid]["info"]["device"]
    enabled = next(i for i, r in enumerate(events) if r[4] == "2a0000038107013e0501071e00")
    assert events[enabled - 1][4] == "2a000003810701000000000000"
    events[enabled][4] = events[enabled - 1][4]
    failures = await wire_snapshot.replay(data, [sid], require_full=True)
    assert failures[sid].startswith("published")
