"""M Line unit 147 control, dynamic alarm/clock and Audit001 F1 examples."""

from collections import defaultdict
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from scripts.wire_beds import Route
from scripts.wire_beds.mline import build
from scripts.wire_contract import Operation, read_json, timeline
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
        info, commands = scenario["info"], scenario["commands"]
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
        assert {
            name
            for name, row in commands.items()
            if row["status"] == "error" and row.get("intended")
        } == rejected
        assert all(not writes[name] for name in rejected)
        assert ("cover:both_open" in commands) == (layout == "two")
        assert ("cover:head_open" in commands) == (layout != "two")
        assert ("cover:lumbar_open" in commands) == (layout == "four")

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
        for ending, duration, count, stop_count in (("expire", 2000, 10, 1), ("stop", 1375, 7, 2)):
            command = f"lease:{ending}"
            row = commands[command]
            assert row["call"]["mode"] == "stream"
            assert row["call"]["move"]["args"] == ["back_up", 30000]
            assert row["call"]["renew_after_ms"] == 800
            assert row["call"]["duration_ms"] == 1200 < row["ended_ms"] == duration
            assert row["before_release"] == count
            frames = writes[command]
            assert [op.payload.hex() for op in frames] == [key] * count + [stop] * stop_count
            assert [op.at_ms - row["at_ms"] for op in frames[:count]] == list(
                range(0, count * 200, 200)
            )
            release = 300 if okin else 100
            assert frames[count].at_ms - row["at_ms"] == duration + release
            if stop_count == 2:
                assert frames[-1].at_ms - frames[count].at_ms == release + 7

        schedule, disable, query = _SCHEDULES.get(variant, _SCHEDULES["default"])
        once = _ONCE.get(variant, _ONCE["default"])[instant]
        for name, frame in (("scheduled", schedule), ("once", once), ("disable", disable)):
            set_op, query_op = writes[f"alarm:{name}"]
            assert (set_op.payload.hex(), query_op.payload.hex()) == (frame, query)
            assert query_op.at_ms - set_op.at_ms == 307
        alarms = [
            value
            for _, _, _, key, value in stream.published
            if key == "mline_alarm" and value is not None
        ]
        mode = 2 if variant == "smartsainuo" else 5
        assert alarms == (
            []
            if okin
            else ["00:00;0;0;0", f"07:17;130;{mode};1", f"02:17;0;{mode};1", "00:00;0;0;0"]
        )


@pytest.mark.parametrize("sid", ("mline", "mline:ffe", "mline:overwrite"))
def test_sleep_setting_feedback_and_audit001(sid: str) -> None:
    fixture = read_json(_SNAPSHOT)
    scenario = fixture["scenarios"][sid]
    stream = timeline(scenario, fixture["chars"], 0)

    reports: dict[str, list[str]] = defaultdict(list)
    for _, trigger, event, _, payload, *_ in stream.device:
        if type(trigger) is int and event == "notify":
            reports[stream.operations[trigger - 1].command].append(payload)
    assert len(reports["privacy:on"]) == len(reports["privacy:off"]) == 2
    off = "a50b" + "00" * 18
    assert reports["privacy:off"] == [off] * 2
    privacy_tail = "0100" if sid == "mline:ffe" else "0002"
    assert reports["privacy:on"] == [off[:-4] + privacy_tail] * 2

    for key, expected in (
        (
            "mline_privacy",
            [False, False, False, False, False, True, True, False, False] + [False] * 6,
        ),
        ("mline_anti_angle", [0] * 9 + [6, 6, 6, 6, 0, 0]),
        ("mline_heart", [71]),
        ("mline_breath", [17]),
        ("mline_motion", [True]),
        ("mline_boolean_projection", [False]),
    ):
        assert [
            value
            for _, _, _, field, value in stream.published
            if field == key and value is not None
        ] == expected
    live = [
        (index, row[4]) for index, row in enumerate(stream.device, 1) if row[4].startswith("a61003")
    ]
    assert [payload for _, payload in live] == (
        ["a61003", "a61003471106"] if sid == "mline" else ["a61003471106"]
    )
    assert {
        index for _, index, _, field, _ in stream.published if field == "mline_heart" and index
    } == {live[-1][0]}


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
    bed.respond("write", _NORDIC[0], stop, 460, notify)
    bed.respond("before", "-", b"", 460, notify)
