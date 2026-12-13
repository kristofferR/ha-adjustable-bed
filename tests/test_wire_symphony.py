"""Symphony Sleep Sense 2.8.0 literals, route gates and stateful readback."""

from collections import defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from scripts.wire_beds import Route
from scripts.wire_beds.symphony import build
from scripts.wire_contract import Operation, Timeline, missing_time_controls, read_json, timeline

_PATH = Path(__file__).parent / "fixtures"
_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_FFE9 = "0000ffe9-0000-1000-8000-00805f9b34fb"
_LIGHT = "2a0000048100"
_P2_STOP = ("aa000001010400000000", "aa0000010200")

# E-CALENDAR and V01–V16 release literals. AL01/04/05/06 and AV01 alarm
# shapes use the app's Mon–Fri recurring mask be and retained split peer.
_ROUTES = (
    ("symphony", "e6fe16010000000004", ("e6fe16000000000005",), 300,
     "e180039b", "ed8003071ebe1100000000000000009b", 17),
    ("symphony:0:3", "05020000000100", ("05020000000000",), 100,
     "00c0", "0705be05071e000101", 5),
    ("symphony:10:6", "05020000000101", ("05020000000001",), 100,
     "00c0", "0705be05071e000101", 5),
    ("symphony:12:9", "aa000001010401000000", _P2_STOP, 0,
     "2a000003810101", "aa000003020701be0501071e00", 5),
    ("symphony:13:4", "e6fe16010000000004", ("e6fe16000000000005",), 300,
     "2a000003810101", "aa000003020701be0501071e00", 5),
    ("symphony:15:4", "e6fe161000000001f4", ("e6fe16000000000104",), 100,
     "e180039b", "ed800300000000071ebe111505c10db3", 17),
    ("symphony:20:7", "05020000000100", ("05020000000000",), 100,
     "00c0", "0705be05071e000101", 5),
)


def _writes(stream: Timeline) -> dict[str, list[Operation]]:
    grouped: dict[str, list[Operation]] = defaultdict(list)
    for op in stream.operations:
        if type(op.kind) is bool:
            grouped[op.command].append(op)
    return grouped


def _readback(stream: Timeline, command: str, key: str) -> list:
    # An unsubscribe can clear fields at the same instant as the final reply.
    return [
        value
        for at, ordinal, kind, field, value in stream.published
        if kind == "state" and field == f"symphony_{key}" and ordinal and value is not None
        and (event := stream.device[ordinal - 1])[2] == "notify"
        and event[0] == at and stream.operations[event[1] - 1].command == command
    ]


@pytest.mark.parametrize(("sid", "move", "release", "lag", "query", "alarm", "mode"), _ROUTES)
@pytest.mark.parametrize("instant", (0, 1))
def test_clock_alarm_and_renewed_motion_at_each_instant(
    sid: str, move: str, release: tuple[str, ...], lag: int, query: str, alarm: str, mode: int,
    instant: int,
) -> None:
    fixture = read_json(_PATH / "wire_snapshot/symphony.json")
    case = fixture["scenarios"][sid]
    info = case["info"]
    commands = case["commands"] | (info["second"]["commands"] if instant else {})
    stream = timeline(case, fixture["chars"], instant)
    writes = _writes(stream)
    assert info["receiver"] == "model" and not info.get("gaps")
    assert info["time_controls"] == ["clock", "alarm"]
    writer = _FFE9 if sid == "symphony:20:7" else _TX
    assert all(op.kind is True and op.characteristic == writer for ops in writes.values() for op in ops)
    assert [op.characteristic for op in stream.operations if op.kind == "notify"] == [_RX]
    assert [op.characteristic for op in stream.operations if op.kind == "unnotify"] == [_RX]
    assert [(uuid[:8], value) for _, _, kind, uuid, value, *_ in stream.device if kind == "value"] == [
        ("00002a26", "312e312e30"), ("00002a27", "53454e534f525f564f494345"),
    ]
    assert not any(row[2] == "position" for row in stream.published)

    startup = [op.payload.hex() for op in writes["connect"]]
    if sid in ("symphony", "symphony:13:4", "symphony:15:4"):
        clock = ("e780017e00020304050b", "e780017e0610021338b6")[instant]
        assert startup[:2] == [clock, clock]  # Source P1 fall-through repeats the exact same clock.
    elif sid == "symphony:12:9":
        clock = ("aa00000301071a010205030405", "aa00000301071a071004021338")[instant]
        assert startup[:2] == ["2a000005810901ffff00002225124b", clock]
    else:
        clock = ("07041a000205030405", "07041a061004021338")[instant]
        assert startup[0] == clock
    clock_writes = writes["sync_clock"]
    capture = fixture["capture"]["instants"][instant]
    start = datetime.fromisoformat(capture["utc"]).replace(tzinfo=UTC)
    at = (start + timedelta(milliseconds=clock_writes[0].at_ms)).astimezone(ZoneInfo(capture["zone"]))
    hms = bytes((at.hour, at.minute, at.second))
    expected = bytes.fromhex(clock)
    if clock.startswith("e78001"):
        base = expected[:6] + hms
        expected = base + bytes(((255 - sum(base)) & 255,))
        assert [op.payload for op in clock_writes] == [expected, expected]
    else:
        assert [op.payload for op in clock_writes] == [expected[:-3] + hms]
    if sid in ("symphony", "symphony:0:3", "symphony:10:6", "symphony:15:4"):
        assert _readback(stream, "connect", "massage_timer_minutes") == [20]
        assert _readback(stream, "connect", "massage_running") == [True]
    if sid in ("symphony:10:6", "symphony:15:4"):
        expected_strengths = (2, 3) if sid == "symphony:10:6" else (3, 2)
        for side, strength in zip(("left", "right"), expected_strengths, strict=True):
            assert _readback(stream, "connect", f"head_strength_{side}") == [strength]

    enable = "alarm:enable_local"
    prep_count = commands[enable]["step_starts"][1][1]
    enable_writes = writes[enable]
    repeated = 1 if query == "2a000003810101" else 2
    # The SS800/selector-4 combination has a P1 startup clock and a fixed P2 alarm page.
    if sid == "symphony:13:4":
        assert enable_writes[0].payload.hex().startswith(
            ("aa00000301071a01020503", "aa00000301071a07100402")[instant]
        )
    assert [op.payload.hex() for op in enable_writes[prep_count - 2:]] == [
        query, query, *[alarm] * repeated, query,
    ]
    if repeated == 2:
        assert enable_writes[prep_count + 1].at_ms - enable_writes[prep_count].at_ms == 307
    for key, value in (("enabled", True), ("week", 190), ("mode", mode), ("hour", 7), ("minute", 30)):
        assert _readback(stream, enable, f"alarm_{key}")[-1] == value
    disable = "alarm:disable_local"
    assert _readback(stream, disable, "alarm_enabled")[-1] is False
    if sid in ("symphony:10:6", "symphony:15:4"):
        for command in (enable, disable):
            assert _readback(stream, command, "alarm_enabled_right") == [True] * 3
            assert _readback(stream, command, "alarm_hour_right") == [21] * 3
    if sid == "symphony:10:6":
        conflict = commands["alarm:reject_same_time"]
        assert conflict["status"] == "error" and conflict["intended"]
        assert len(writes["alarm:reject_same_time"]) == conflict["step_starts"][1][1]

    for name, ended, repeats in (("lease:expire", 2000, 1), ("lease:stop", 1375, 2)):
        lease = commands[name]
        assert (lease["status"], lease["ended_ms"], lease["before_release"]) == ("ok", ended, 1)
        assert lease["call"]["mode"] == "latched"
        assert (lease["call"]["duration_ms"], lease["call"]["renew_after_ms"]) == (1200, 800)
        ops = writes[name]
        extra = _P2_STOP if sid == "symphony:13:4" and repeats == 2 else ()
        assert [op.payload.hex() for op in ops] == [move, *(release * repeats), *extra]
        assert ops[1].at_ms - ops[0].at_ms == ended + lag
    assert commands["child:reject_motion"]["intended"] and "child:reject_motion" not in writes
    assert stream.published[-1][-1] is None


def test_soundwave_state_changes_and_fifth_axis_has_its_own_driver() -> None:
    fixture = read_json(_PATH / "wire_snapshot/symphony.json")
    case = fixture["scenarios"]["symphony:12:9"]
    stream = timeline(case, fixture["chars"], 0)
    writes = _writes(stream)
    green = "select:symphony_light_color=green"
    assert [op.payload.hex() for op in writes[green]] == [_LIGHT, "aa0000040105020500000028", _LIGHT]
    assert _readback(stream, green, "light_color_name")[-1] == "green"
    assert _readback(stream, green, "light_brightness")[-1] == 40
    assert _readback(stream, "switch:symphony_light=off", "light_on")[-1] is False
    # CL24: zero cached color is clamped to white when changing brightness.
    brightness = "number:symphony_light_brightness=80"
    assert writes[brightness][1].payload.hex() == "aa0000040105020100000050"
    for action, setting, key, value in (
        ("head_strength", "aa0000060203000108", "head_strength", 3),
        ("foot_strength", "aa0000060203000206", "foot_strength", 2),
        ("wave_next", "aa00000603020004", "massage_wave", 4),
        ("timer", "aa0000060b0400010807", "massage_timer_minutes", 30),
    ):
        name = f"button:symphony_massage_{action}"
        assert writes[name][1].payload.hex() == setting
        assert _readback(stream, name, key)[-1] == value
    assert _readback(stream, "switch:symphony_privacy=on", "privacy")[-1] is True
    assert _readback(stream, "number:symphony_prompt_volume=15", "prompt_volume")[-1] == 15

    ss800 = timeline(fixture["scenarios"]["symphony:13:4"], fixture["chars"], 0)
    lift = _writes(ss800)["cover:elevation_open"]
    assert [op.payload.hex() for op in lift] == ["aa000001010400010000", *_P2_STOP]


def test_prepare_only_does_not_count_as_alarm_programming() -> None:
    case = read_json(_PATH / "wire_snapshot/symphony.json")["scenarios"]["symphony:12:9"]
    assert not missing_time_controls(case)
    second = case["info"]["second"]["commands"]["alarm:enable_local"]
    assert second["step_starts"][1][1] == 3
    # The first two compact runs are the clock and two queries. Remove only
    # operations of the second (setting) step, at the second instant.
    second["writes"] = second["writes"][:2]
    assert missing_time_controls(case) == {"alarm"}


def test_source_literal_exchange_and_altered_checksum_or_stop() -> None:
    layouts = read_json(_PATH / "wire_inputs/symphony.json")["layouts"]
    legacy = build(Route("symphony", "4", "arbitrary label", layouts["symphony"], {"product_type": "0"}))
    sonic = build(Route("symphony", "9", "arbitrary label", layouts["symphony"], {"product_type": "12"}))
    assert legacy is not None and sonic is not None
    replies: list[str] = []

    def receive(uuid: str, data: bytes) -> None:
        assert uuid == _RX
        replies.append(data.hex())

    def send(payload: str, *, p2: bool = False) -> None:
        (sonic if p2 else legacy).bed.respond("write", _TX, bytes.fromhex(payload), 0, receive)

    for recipe in (legacy, sonic):
        recipe.bed.respond("subscribe", _RX, b"", 0, receive)
    send("ed8003071e3e1100000000000000001b")  # AL01
    with pytest.raises(ValueError, match="invalid Symphony P1 alarm table"):
        send("ed8003071e3e1100000000000000001c")
    send("e180039b")
    assert replies == ["a50c0e003e11071e0001"]

    send("aa0000030207013e0501071e00", p2=True)  # AV01
    send("2a000003810101", p2=True)
    assert replies[-1] == "2a0000038107013e0501071e00"
    send("aa000001010401000000", p2=True)  # V06
    send(_P2_STOP[0], p2=True)  # V09
    with pytest.raises(ValueError, match="must be followed by command STOP"):
        send("aa0000010201", p2=True)
    send(_P2_STOP[1], p2=True)  # V10
    sonic.bed.respond("before", "-", b"", 0, receive)


def test_valid_driver_frame_is_rejected_on_a_page_without_its_axis() -> None:
    layout = read_json(_PATH / "wire_inputs/symphony.json")["layouts"]["symphony"]
    recipe = build(Route("symphony", "6", "arbitrary label", layout, {"product_type": "10"}))
    assert recipe is not None
    bed = recipe.bed

    def no_reply(uuid: str, data: bytes) -> None:
        pytest.fail(f"unexpected motion reply {data.hex()} on {uuid}")

    bed.respond("subscribe", _RX, b"", 0, no_reply)
    # Selector 6's split head command is P3 with side 1. A nearby mask for
    # axis 3 has valid framing, but this product uses axis 4 for elevation.
    with pytest.raises(ValueError, match="unknown Symphony legacy command"):
        bed.respond("write", _TX, bytes.fromhex("05020000001001"), 0, no_reply)
    bed.respond("write", _TX, bytes.fromhex("05020000004001"), 0, no_reply)
    bed.respond("write", _TX, bytes.fromhex("05020000000001"), 100, no_reply)
    bed.respond("before", "-", b"", 107, no_reply)
