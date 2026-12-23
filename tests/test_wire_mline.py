"""M Line 1.2.2 control, dynamic alarm/clock and Audit001 F1 examples."""

from collections import defaultdict
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from scripts import wire_snapshot
from scripts.wire_beds import Route
from scripts.wire_beds.mline import build
from scripts.wire_contract import Operation, Timeline, ordered, read_json, timeline
from scripts.wire_inputs import case

_SNAPSHOT = Path(__file__).parent / "fixtures/wire_snapshot/mline.json"
_UART = "-b5a3-f393-e0a9-e50e24dcca9e"
_SIG = "-0000-1000-8000-00805f9b34fb"
_NORDIC = ("6e400002" + _UART, "6e400003" + _UART)
_FFE = ("0000ffe9" + _SIG, "0000ffe4" + _SIG)
_STARTUP_CLOCKS = {
    "sleep": ("07047e000204030405", "07047e061003021338"),
    "smart": ("07041a000205030405", "07041a061004021338"),
    "smartsainuo": ("070426010205030405", "070426071604021956"),
    "okin": ("e780017e00020304050b", "e780017e0610021338b6"),
}
_SCHEDULES = {
    "okin": ("ed8003071182110000000000000000e4", "ed80030000000000000000000000008f", "e180039b"),
    "smartsainuo": ("070582020717000101", "070500000000000000", "00c0"),
    "default": ("070582050711000101", "070500000000000000", "00c0"),
}
_ONCE = {
    "okin": ("ed80030211401100000000000000002b", "ed80030211201100000000000000004b"),
    "smartsainuo": ("070540020217000101", "070520020217000101"),
    "default": ("070540050211000101", "070520050211000101"),
}


def _reports(run: Timeline, command: str) -> dict[int, str]:
    """Return the input indices that can be the source of a state update."""
    return {
        index: row[4]
        for index, row in enumerate(run.device, 1)
        if row[2] == "notify"
        and isinstance(row[1], int)
        and run.operations[row[1] - 1].command == command
    }


@pytest.mark.parametrize("instant", (0, 1))
def test_wire_mline_routes(instant: int) -> None:
    fixture = read_json(_SNAPSHOT)
    scenarios = fixture["scenarios"]
    assert len(scenarios) == 18
    reference = fixture["capture"]["instants"][instant]
    start = (
        datetime.fromisoformat(reference["utc"])
        .replace(tzinfo=UTC)
        .astimezone(ZoneInfo(reference["zone"]))
    )
    for sid, scenario in scenarios.items():
        info = scenario["info"]
        commands = dict(
            ordered(scenario["commands"], info["second"]["commands"] if instant else {})
        )
        variant = info["setup"]["protocol_variant"]
        layout = info["setup"]["entry_data"]["product_type"]
        okin = variant == "okin"
        tx, rx = _FFE if sid in {"mline:ffe", "mline:overwrite"} else _NORDIC
        assert info["receiver"] == "model" and not info.get("gaps")
        assert info["time_controls"] == ["clock", "alarm"]

        stream = timeline(scenario, fixture["chars"], instant)
        writes: dict[str, list[Operation]] = defaultdict(list)
        for operation in stream.operations:
            if operation.kind is False:
                assert operation.characteristic == tx
                writes[operation.command].append(operation)
            else:
                assert operation.kind in {"read", "notify"}
                if operation.kind == "notify":
                    assert operation.characteristic == rx
        assert [op.kind for op in stream.operations[:3]] == ["notify", "read", "read"]
        assert [op.characteristic for op in stream.operations[1:3]] == [
            "00002a26" + _SIG,
            "00002a27" + _SIG,
        ]

        rejected = {"head_up", "head_down"} if layout == "two" else set()
        if layout != "four":
            rejected |= {"lumbar_up", "lumbar_down"}
        errors = {name for name, row in commands.items() if row["status"] == "error"}
        assert errors == rejected | ({"fault:link_loss"} if sid == "mline:ffe" else set())
        assert all(commands[name]["intended"] for name in errors)
        assert all(not writes[name] for name in rejected)

        clock_count = 2 if okin else 1
        startup_clock = _STARTUP_CLOCKS.get(variant, _STARTUP_CLOCKS["smart"])[instant]
        assert [op.payload.hex() for op in writes["connect"][:clock_count]] == [
            startup_clock
        ] * clock_count
        checks = writes["connect"][clock_count:]
        if okin:
            assert not checks
        else:
            check, resend = checks
            assert check.payload == resend.payload == b"\0\xb0"
            assert resend.at_ms - check.at_ms == (1007 if variant == "smartsainuo" else 307)
        clock = writes["sync_clock"]
        assert len(clock) == clock_count
        local = start + timedelta(milliseconds=clock[0].at_ms)
        if variant == "smartsainuo":
            expected_hms = bytes.fromhex(local.strftime("%H %M %S"))
        else:
            expected_hms = bytes((local.hour, local.minute, local.second))
        for op in clock:
            assert op.payload[:6].hex() == startup_clock[:12]
            assert op.payload[6:9] == expected_hms
            if okin:
                assert sum(op.payload) % 256 == 255

        key, stop = (
            ("e6fe16010000000004", "e6fe16000000000005")
            if okin
            else ("05020000000100", "05020000000000")
        )
        release = 300 if okin else 100
        for axis, available, raw, extended in (
            ("both", layout == "two", "05020000000500", "e6fe16050000000000"),
            ("head", layout != "two", "05020000001000", "e6fe161000000000f5"),
            ("lumbar", layout == "four", "05020000004000", "e6fe164000000000c5"),
        ):
            command = f"cover:{axis}_open"
            assert (command in commands) == available
            if available:
                assert [
                    (op.at_ms - commands[command]["at_ms"], op.payload.hex())
                    for op in writes[command]
                ] == [
                    *((t, extended if okin else raw) for t in range(0, 2000, 200)),
                    (2000 + release, stop),
                ]
        assert [op.payload.hex() for op in writes["button:mline_light"]] == [
            "e6fe16000002000003" if okin else "05020002000000"
        ]
        massage = "button:mline_massage_start"
        assert (massage in commands) == bool(info["setup"]["entry_data"].get("has_massage"))
        if massage in commands:
            assert [
                (op.at_ms - commands[massage]["at_ms"], op.payload.hex()) for op in writes[massage]
            ] == (
                [(0, "e6fe16000100000004")]
                if okin
                else [
                    (0, "05020000010000"),
                    (7, "00b0"),
                    (1014 if variant == "smartsainuo" else 314, "00b0"),
                ]
            )
        for ending, duration, count in (("expire", 2000, 10), ("stop", 1375, 7)):
            command = f"lease:{ending}"
            row = commands[command]
            assert row["call"]["mode"] == "stream"
            assert row["call"]["move"]["args"] == ["back_up", 30000]
            assert row["call"]["renew_after_ms"] == 800
            assert row["call"]["duration_ms"] == 1200 < row["ended_ms"] == duration
            assert row["before_release"] == count
            frames = writes[command]
            assert [op.payload.hex() for op in frames] == [key] * count + [stop]
            assert [op.at_ms - row["at_ms"] for op in frames[:count]] == list(
                range(0, count * 200, 200)
            )
            assert frames[count].at_ms - row["at_ms"] == duration + release

        schedule, disable, query = _SCHEDULES.get(variant, _SCHEDULES["default"])
        once = _ONCE.get(variant, _ONCE["default"])[instant]
        mode = 2 if variant == "smartsainuo" else 5
        for name, frame, reply, state in (
            ("scheduled", schedule, f"82{mode:02x}0711", f"07:17;130;{mode};1"),
            ("once", once, f"{('40', '20')[instant]}{mode:02x}0211", f"02:17;0;{mode};1"),
            ("disable", disable, "00000000", "00:00;0;0;0"),
        ):
            set_op, query_op = writes[f"alarm:{name}"]
            assert (set_op.payload.hex(), query_op.payload.hex()) == (frame, query)
            assert query_op.at_ms - set_op.at_ms == 307
            reports = _reports(stream, f"alarm:{name}")
            assert list(reports.values()) == [frame if okin else f"a50c0e00{reply}0001"]
            (index,) = reports
            assert stream.operations[stream.device[index - 1][1] - 1] is query_op
            assert [
                value
                for _, source, _, field, value in stream.published
                if field == "mline_alarm" and source in reports
            ] == ([] if okin else [state])


@pytest.mark.parametrize(
    ("variant", "mode_bytes", "reported"),
    (
        ("sleep", ("01", "09", "06", "08", "04"), ("zg", "flat", "m2", "vibration", "antisnore")),
        ("smartsainuo", ("00", "00", "03", "00", "00"), ("zg", "zg", "m2", "zg", "zg")),
        ("okin", ("00", "00", "13", "00", "00"), ()),
    ),
)
def test_alarm_mode_remapping(
    variant: str, mode_bytes: tuple[str, ...], reported: tuple[str, ...]
) -> None:
    fixture = read_json(_SNAPSHOT)
    scenario = fixture["scenarios"][f"mline:{variant}:four"]
    run = timeline(scenario, fixture["chars"], 0)
    observed = []
    for name, mode in zip(
        ("zero_g", "flat", "memory_2", "massage", "anti_snore"), mode_bytes, strict=True
    ):
        command = f"alarm:{name}"
        setter, query = [op for op in run.operations if op.command == command]
        assert query.at_ms - setter.at_ms == 307
        if variant == "okin":
            assert setter.payload.hex() == (
                "ed8003071182130000000000000000e2"
                if mode == "13"
                else "ed8003071182000000000000000000f5"
            )
            assert query.payload.hex() == "e180039b"
            reports = _reports(run, command)
            assert list(reports.values()) == [setter.payload.hex()]
            assert not any(
                key == "mline_alarm" and source in reports for _, source, _, key, _ in run.published
            )
        else:
            minute = "17" if variant == "smartsainuo" else "11"
            assert setter.payload.hex() == f"070582{mode}07{minute}000101"
            assert query.payload.hex() == "00c0"
            reports = _reports(run, command)
            assert list(reports.values()) == [f"a50c0e0082{mode}07110001"]
            observed.extend(
                value
                for _, src, _, key, value in run.published
                if src in reports and key == "mline_alarm_mode"
            )
    assert tuple(observed) == reported


@pytest.mark.parametrize("sid", ("mline", "mline:ffe", "mline:overwrite", "mline:sleep:four"))
@pytest.mark.parametrize("instant", (0, 1))
def test_sleep_setting_feedback_and_audit001(sid: str, instant: int) -> None:
    fixture = read_json(_SNAPSHOT)
    scenario = fixture["scenarios"][sid]
    stream = timeline(scenario, fixture["chars"], instant)
    off = "a50b" + "00" * 18
    privacy_tail = "0100" if sid == "mline:ffe" else "0002"
    enabled = off[:30] + "0106000000"
    # The elevation demo and both privacy changes preserve the medium setting.
    prior = off
    if sid == "mline:sleep:four":
        prior = off[:30] + "0103000000"
        assert list(_reports(stream, "anti_snore:elevation:3").values()) == [prior, prior]
        assert list(_reports(stream, "anti_snore:demo_elevation").values()) == [prior, prior]
    for name, control, reply, field, expected in (
        ("privacy:on", "01b201", prior[:-4] + privacy_tail, "mline_privacy", True),
        ("privacy:off", "01b200", prior, "mline_privacy", False),
        ("anti_snore:enable", "040b010602", enabled, "mline_anti_angle", 6),
        ("anti_snore:demo", "040b020101", enabled, "mline_anti_angle", 6),
        ("anti_snore:disable", "040b000000", off, "mline_anti_angle", 0),
    ):
        frames = [op for op in stream.operations if op.command == name]
        assert [op.payload.hex() for op in frames] == [control] * (
            1 if field == "mline_privacy" else 2
        ) + ["00b0"] * 2
        assert [op.at_ms - frames[0].at_ms for op in frames] == (
            [0, 7, 314] if field == "mline_privacy" else [0, 307, 614, 921]
        )
        reports = _reports(stream, name)
        assert list(reports.values()) == [reply, reply]
        assert [
            (source, v)
            for _, source, _, k, v in stream.published
            if k == field and source in reports
        ] == [(index, expected) for index in reports]
    live = {
        index: row[4] for index, row in enumerate(stream.device, 1) if row[4].startswith("a61003")
    }
    assert list(live.values()) == (
        ["a61003", "a61003471106"] if sid == "mline" else ["a61003471106"]
    )
    valid = max(live)
    assert [
        (index, field, value) for _, index, _, field, value in stream.published if index in live
    ] == [
        (valid, "mline_motion_window", [True]),
        (valid, "mline_heart", 71),
        (valid, "mline_breath", 17),
        (valid, "mline_motion", True),
        (valid, "mline_boolean_projection", False),
    ]


@pytest.mark.parametrize("instant", (0, 1))
def test_history_ack_uses_the_current_transfer_only(instant: int) -> None:
    fixture = read_json(_SNAPSHOT)
    scenario = fixture["scenarios"]["mline"]
    info = scenario["info"]
    run = timeline(scenario, fixture["chars"], instant)
    commands = dict(ordered(scenario["commands"], info["second"]["commands"] if instant else {}))
    assert commands["history:all"]["call"] == {
        "service": "mline.history_ack",
        "data": {"all_records": True},
        "expect": "supported",
    }
    assert "entropy" not in info
    recent = "a63000000003017e0001170a"
    for command, request, replies in (
        ("history:new", "01b102", [recent]),
        ("history:all", "01b101", ["a63100000003017e00011700" + recent]),
        ("history:no_new", "01b102", []),
    ):
        frames = [(0, request), (307, request)]
        if command == "history:all":
            frames += [(1007, "01b301"), (1314, "01b301")]
        assert [
            (op.at_ms - commands[command]["at_ms"], op.payload.hex())
            for op in run.operations
            if op.command == command
        ] == frames
        assert list(_reports(run, command).values()) == replies


def test_history_ack_cannot_cross_a_disconnect() -> None:
    scenario, layout = case("mline")
    recipe = build(Route(scenario.bed_type, "sleep", "other", layout, scenario.entry_data))
    assert recipe is not None
    bed = recipe.bed
    replies: list[bytes] = []

    def notify(uuid: str, data: bytes) -> None:
        assert uuid == _NORDIC[1]
        replies.append(data)

    new = bytes.fromhex("01b102")
    ack = bytes.fromhex("01b301")
    bed.respond("subscribe", _NORDIC[1], b"", 0, notify)
    bed.respond("write", _NORDIC[0], new, 7, notify)
    with pytest.raises(ValueError, match="request repeat"):
        bed.respond("write", _NORDIC[0], bytes.fromhex("01b101"), 314, notify)
    bed.respond("write", _NORDIC[0], new, 314, notify)
    with pytest.raises(ValueError, match="before a completed transfer"):
        bed.respond("write", _NORDIC[0], ack, 1006, notify)
    bed.respond("disconnect", "-", b"", 1007, notify)
    bed.respond("subscribe", _NORDIC[1], b"", 1010, notify)
    with pytest.raises(ValueError, match="before a completed transfer"):
        bed.respond("write", _NORDIC[0], ack, 1014, notify)
    bed.respond("write", _NORDIC[0], new, 1021, notify)
    bed.respond("write", _NORDIC[0], new, 1328, notify)
    assert replies == [bytes.fromhex("a63000000003017e0001170a")] * 2


def test_ffe_loss_between_refreshes_requires_a_new_subscription() -> None:
    fixture = read_json(_SNAPSHOT)
    scenario = fixture["scenarios"]["mline:ffe"]
    run = timeline(scenario, fixture["chars"], 0)
    lost = scenario["commands"]["fault:link_loss"]
    assert lost["error"] == "ConnectionError"
    assert not scenario["info"].get("interrupted_writes")
    assert [op.payload.hex() for op in run.operations if op.command == "fault:link_loss"] == [
        "05020000000100"
    ]
    assert [row for row in run.device if row[2] == "disconnect"] == [
        [lost["at_ms"] + 155, "before:fault:link_loss", "disconnect", "-", "", "link_loss"]
    ]
    reconnect = scenario["commands"]["reconnect:fault:link_loss"]
    assert reconnect["at_ms"] == lost["at_ms"] + 300
    assert reconnect["handles"][:2] == [[258, _FFE[0]], [260, _FFE[1]]]
    assert (
        next(op for op in run.operations if op.command == "reconnect:fault:link_loss").kind
        == "notify"
    )
    assert [op.payload.hex() for op in run.operations if op.command == "after:reconnect"] == [
        *(["05020000000200"] * 10),
        "05020000000000",
    ]


def test_last_endpoint_wins_before_property_checks() -> None:
    scenario, layout = case("mline:overwrite")
    route = Route(
        scenario.bed_type, scenario.protocol_variant, "other", layout, scenario.entry_data
    )
    assert build(route) is not None
    for target in _FFE:
        properties = {**layout["properties"], target: ["write"]}
        assert build(replace(route, layout={**layout, "properties": properties})) is None
    # A mixed GATT table can override only the writer.
    layout["services"].pop("0000ffe0" + _SIG)
    recipe = build(route)
    assert recipe is not None

    def silent(uuid: str, data: bytes) -> None:
        pytest.fail(f"Unexpected notification on {uuid}: {data!r}")

    with pytest.raises(ValueError, match="Unexpected GATT"):
        recipe.bed.respond("subscribe", _FFE[1], b"", 0, silent)
    recipe.bed.respond("subscribe", _NORDIC[1], b"", 0, silent)
    light = bytes.fromhex("05020002000000")
    with pytest.raises(ValueError, match="Unexpected GATT"):
        recipe.bed.respond("write", _NORDIC[0], light, 1, silent)
    recipe.bed.respond("write", _FFE[0], light, 2, silent)


def test_changed_alarm_and_unavailable_combined_axis() -> None:
    scenario, layout = case("mline:smartsainuo:four")
    route = Route(
        scenario.bed_type, scenario.protocol_variant, "renamed", layout, scenario.entry_data
    )
    recipe = build(route)
    assert recipe is not None
    assert build(replace(route, bed_type="sinca_comfort")) is None
    assert build(replace(route, bed_type="meise_motion")) is None
    notifications: list[bytes] = []

    def notify(uuid: str, data: bytes) -> None:
        assert uuid == _NORDIC[1]
        notifications.append(data)

    bed = recipe.bed
    bed.respond("subscribe", _NORDIC[1], b"", 0, notify)
    # Alter the report's 07:17 vector to 16:49. Only the minute uses BCD.
    bed.respond("write", _NORDIC[0], bytes.fromhex("07 05 82 02 10 49 00 01 01"), 20, notify)
    with pytest.raises(ValueError, match="before the set/disable delay"):
        bed.respond("write", _NORDIC[0], b"\0\xc0", 319, notify)
    bed.respond("write", _NORDIC[0], b"\0\xc0", 320, notify)
    assert notifications == [bytes.fromhex("A5 0C 0E 00 82 02 10 31 00 01")]
    with pytest.raises(ValueError, match="BCD digit"):
        bed.respond("write", _NORDIC[0], bytes.fromhex("07 05 82 02 10 4A 00 01 01"), 330, notify)
    with pytest.raises(ValueError, match="unavailable on this layout"):
        bed.respond("write", _NORDIC[0], bytes.fromhex("05 02 00 00 00 05 00"), 340, notify)
    bed.respond("write", _NORDIC[0], bytes.fromhex("05 02 00 00 00 40 00"), 350, notify)
    stop = bytes.fromhex("05 02 00 00 00 00 00")
    with pytest.raises(ValueError, match="before the release delay"):
        bed.respond("write", _NORDIC[0], stop, 449, notify)
    with pytest.raises(ValueError, match="without STOP"):
        bed.respond("before", "-", b"", 460, notify)
    with pytest.raises(ValueError, match="without STOP"):
        bed.respond("write", _NORDIC[0], bytes.fromhex("05020002000000"), 460, notify)
    bed.respond("write", _NORDIC[0], stop, 460, notify)
    bed.respond("before", "-", b"", 460, notify)


async def test_replay_rejects_stale_disabled_reply_to_a_set_alarm() -> None:
    fixture = read_json(_SNAPSHOT)
    assert not await wire_snapshot.replay(fixture, ["mline"], require_full=True)
    replies = fixture["scenarios"]["mline"]["info"]["device"]
    next(row for row in replies if row[4] == "a50c0e00820507110001")[4] = "a50c0e00000000000001"
    failures = await wire_snapshot.replay(fixture, ["mline"], require_full=True)
    assert "published" in failures["mline"]
