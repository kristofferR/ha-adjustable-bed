"""M3 Ambient 1.1.11 A46 one-shot motion and six-zone readback over one link."""

import json
from pathlib import Path

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Notify, Route
from scripts.wire_beds.ambient import AmbientBed, build

_WRITE = "6e40aa02-b5a3-f393-e0a9-e50e24dcca9e"
_NOTIFY = "6e40aa03-b5a3-f393-e0a9-e50e24dcca9e"
_STATUS = "24239c420000de410d"
_HEAT = "519f030103f7"
_COLD = "519f0208030600000000000003"
_HOT = "519f020803061e000000000021"
_TWO_HOURS = "519f5503aa0102f5"
_TWELVE_HOURS = "519f5503aa010cff"
_ZONES = [
    f"ambient_{side}_{zone}_heat"
    for side in ("right", "left")
    for zone in ("shoulder", "torso", "legs")
]
_HIGH = "number:ambient_right_shoulder_heat=30"


def test_split_side_selection_and_intermediate_measurements() -> None:
    bed = AmbientBed(split=True)
    samples: list[str] = []

    def notify(char: str, data: bytes) -> None:
        assert char == _NOTIFY
        samples.append(data.hex())

    def write(frame: str, now_ms: int = 0) -> None:
        bed.respond("write", _WRITE, bytes.fromhex(frame), now_ms, notify)

    with pytest.raises(ValueError, match="Unexpected Ambient write"):
        write(_STATUS)
    bed.respond("subscribe", _NOTIFY, b"", 0, notify)
    with pytest.raises(ValueError, match="selector"):
        write("26258009cc00090000000000000000410a13")
    with pytest.raises(ValueError, match="template"):
        write("26258009bb01090000000000000000410a13")
    with pytest.raises(ValueError, match="one-piece bed"):
        write("24235555000000410d")  # One-piece Home flat.
    with pytest.raises(ValueError, match="checksum"):
        write("242382790015ef410d")
    write("26258009bb00090000000000000000410a13")
    assert not samples  # Delivery alone is not a position report.
    write(_STATUS, 200)
    assert samples == [
        "26259f79aa290b0708151700536a0000410a",
        "26259f79bb120b0008151700536a0000410a",
    ]
    bed.respond("before", "-", b"", 1000, notify)
    assert samples[-1] == "26258009bb00090000000000080000410a13"
    write(_STATUS, 1200)
    assert samples[-2][10:18] == "29000708"  # Left head and neck stay put, feet shared.
    assert samples[-1][10:18] == "09000008"


def test_timer_requires_the_correct_power_transition_and_delayed_confirmation() -> None:
    bed = AmbientBed(split=False)
    replies: list[str] = []

    def notify(char: str, data: bytes) -> None:
        replies.append(data.hex())

    def write(frame: str, at_ms: int) -> None:
        bed.respond("write", _WRITE, bytes.fromhex(frame), at_ms, notify)

    bed.respond("subscribe", _NOTIFY, b"", 0, notify)
    with pytest.raises(ValueError, match="P2 checksum"):
        write("519f010803060000000000181b", 0)
    write("519f010803060000000000181a", 0)  # High threshold on the last zone.
    write(_HEAT, 100)
    assert replies == [_COLD]
    with pytest.raises(ValueError, match="confirmed heat"):
        write(_TWO_HOURS, 3100)
    write(_HEAT, 3200)
    assert replies[-1] == "519f020803060000000000181b"
    with pytest.raises(ValueError, match="three-second delay"):
        write(_TWO_HOURS, 6199)
    with pytest.raises(ValueError, match="power transition"):
        write(_TWELVE_HOURS, 6200)
    write(_TWO_HOURS, 6200)
    write("519f010803060300000000181d", 6500)
    write(_HEAT, 6800)
    with pytest.raises(ValueError, match="power transition"):
        write(_TWO_HOURS, 9800)
    write(_HEAT, 6200 + 7_199_999)
    write(_HEAT, 6200 + 7_200_000)
    assert replies[-2:] == ["519f020803060300000000181e", _COLD]
    write("519f0108030600000000001719", 7_207_000)
    write(_HEAT, 7_207_300)
    bed.respond("disconnect", "-", b"", 7_207_500, notify)
    bed.respond("subscribe", _NOTIFY, b"", 7_208_000, notify)
    # The new link has to report the heat before the timer it still needs.
    with pytest.raises(ValueError, match="confirmed heat"):
        write(_TWELVE_HOURS, 7_210_300)
    write(_HEAT, 7_210_400)
    write(_TWELVE_HOURS, 7_213_400)
    write(_HEAT, 7_213_400 + 43_200_000)
    assert replies[-1] == _COLD


@pytest.mark.parametrize(
    ("char", "properties", "reason"),
    [
        (_WRITE, ["write-without-response"], "a 6e40aa02 write-with-response role"),
        (_NOTIFY, ["indicate"], "a 6e40aa03 notification role"),
    ],
)
async def test_setup_refuses_the_wrong_gatt_mode(
    char: str, properties: list[str], reason: str
) -> None:
    scenario, layout = wire_inputs.case("ambient")
    route = Route("ambient", "one_piece", "arbitrary", layout, scenario.entry_data)
    assert build(route) is not None
    layout["properties"][char] = properties
    assert build(route) is None
    clock = wire_snapshot.FakeClock()
    recorder = wire_snapshot.Recorder(clock)
    with wire_snapshot.virtual_time(clock):
        configured, client = wire_snapshot.capture_client(scenario, recorder, layout)
        controller = await wire_snapshot._build(configured, client)
        result = await wire_snapshot._connect(controller, recorder, clock)
    assert (result["status"], result["error"], result["detail"]) == (
        "error",
        "BleakError",
        f"M3 Ambient requires {reason}",
    )
    assert not result["writes"]


@pytest.mark.parametrize("instant", [0, 1])
def test_both_layouts_cover_the_applicable_frozen_writes(instant: int) -> None:
    snapshot = wire_store.load(family="ambient")
    frames = {
        op.payload
        for case in snapshot["scenarios"].values()
        for op in wire_contract.timeline(case, snapshot["chars"], instant).operations
        if op.kind is True and op.characteristic == _WRITE
    }
    vectors = json.loads((Path(__file__).parent / "fixtures/ambient/writes.json").read_text())
    # Q2's dead heater query and the position query with no usable state.
    assert {v["id"] for v in vectors if bytes.fromhex(v["expected_bytes"]) not in frames} == {
        "query-1",
        "query-2",
    }


@pytest.mark.parametrize("sid", ["ambient", "ambient:split"])
@pytest.mark.parametrize("instant", [0, 1])
def test_one_shot_target_feedback_and_reconnect(sid: str, instant: int) -> None:
    snapshot = wire_store.load(family="ambient")
    case = snapshot["scenarios"][sid]
    info = case["info"]
    trace = wire_contract.timeline(case, snapshot["chars"], instant)
    overlay = info["second"] if instant else {}
    commands = dict(wire_contract.ordered(case["commands"], overlay.get("commands", {})))
    split = sid == "ambient:split"
    assert info["time_controls"] == []
    assert info["no_lease"] == "Controller declares no renewable hold"
    assert not overlay.get("interrupted_writes", info.get("interrupted_writes"))
    assert [
        (op.command, op.characteristic, op.kind) for op in trace.operations if op.kind is not True
    ] == [
        ("connect", _NOTIFY, "notify"),
        ("reconnect:fault:link_loss", _NOTIFY, "notify"),
        ("link:unsubscribe", _NOTIFY, "unnotify"),
    ]
    assert all(op.characteristic == _WRITE for op in trace.operations if op.kind is True)

    def writes(command: str) -> list[tuple[int, str]]:
        return [
            (op.at_ms - commands[command]["at_ms"], op.payload.hex())
            for op in trace.operations
            if op.command == command and op.kind is True
        ]

    queries = [_STATUS, _HEAT, "519f030104f8", "519f030108fc", "519f030109fd", "519f03012216"]
    for startup in ("connect", "reconnect:fault:link_loss"):
        assert writes(startup) == [(i * 107, frame) for i, frame in enumerate(queries)]
    assert commands["stop_all"]["intended"] and not writes("stop_all")
    if split:
        assert commands["preset_flat"]["intended"] and not writes("preset_flat")
        for side, selector in (("left", "aa"), ("right", "bb")):
            assert writes(f"button:ambient_{side}_flat") == [
                (100, f"26258009{selector}00000000000000000000410a13")
            ]
        zero_g = "26258009bb00170018000000000000410a13"
        assert writes("position:tv") == [(0, "26258009aa00290010000000000000410a13")]
    else:
        assert writes("preset_flat") == [(100, "24235555000000410d")]
        assert writes("button:ambient_tv") == [(100, "2423800900290010000000000000410a13")]
        zero_g = "2423800900170018000000080000410a13"
        assert writes("position:tv") == [(0, "2423800900290010000000080000410a13")]

    for end, started, ended, following in (
        ("expire", 100, 103, "lease:stop"),
        ("stop", 0, 3, "position:tv"),
    ):
        command = f"lease:{end}"
        row = commands[command]
        assert row["call"]["mode"] == "finite_probe"
        assert row["call"].get("cancel_only", False) is (end == "stop")
        assert (row["ended_ms"], row["before_release"]) == (ended, 1)
        assert writes(command) == [(started, zero_g)]
        # Each admitted write settles despite cancellation, without a STOP frame.
        assert [r[4] for r in trace.device if r[1] == f"before:{following}"] == [
            "26258009bb00170018000000080000410a13" if split else zero_g
        ]

    fault = commands["fault:link_loss"]
    assert fault["intended"] and fault["error"] == "BedNotConnectedError"
    assert writes("fault:link_loss") == [(0, _STATUS)]
    assert commands["reconnect:fault:link_loss"]["at_ms"] == fault["at_ms"] + 107
    assert [r for r in trace.device if r[2] == "disconnect"] == [
        [fault["at_ms"] + 50, "before:fault:link_loss", "disconnect", "-", "", "link_loss"]
    ]
    assert writes("position:retry") == [
        (100, _STATUS),
        (
            207,
            "26258009bb003c0010000000000000410a13"
            if split
            else "24238009003c0010000000000000410a13",
        ),
    ]
    prefix = "ambient_right_" if split else "ambient_"
    # Refresh reads the head in transit before the final 9-degree report.
    target = "button:" + prefix + "anti_snore"
    head = prefix + "head"
    start = next(op for op in trace.operations if op.command == target)
    assert start.payload[6 if split else 5] == 9
    trigger, refresh = next(
        (i, op)
        for i, op in enumerate(trace.operations, 1)
        if op.command == "button:ambient_refresh" and op.payload.hex() == _STATUS
    )
    raw = "26259f79bb1510000800000000000000410a" if split else "24239f791102000800000000000000410a"
    sample = trace.device.index([refresh.at_ms + 7, trigger, "notify", _NOTIFY, raw, 0]) + 1
    assert [refresh.at_ms + 7, sample, "state", head, 21 if split else 17] in trace.published
    final = "before:number:ambient_left_head=60" if split else "before:button:ambient_home_flat"
    end = next(i for i, event in enumerate(trace.device, 1) if event[1] == final)
    assert start.at_ms < refresh.at_ms < trace.device[end - 1][0] and sample < end
    assert [trace.device[end - 1][0], end, "state", head, 9] in trace.published

    at = commands["position:retry"]["at_ms"] + 207
    assert [(key, value) for t, _, _, key, value in trace.published if t == at] == [
        (prefix + axis, None) for axis in ("head", "feet", "neck")
    ]
    arrival = next(i for i, r in enumerate(trace.device, 1) if r[1] == "before:position:arrived")
    assert [(key, value) for _, source, _, key, value in trace.published if source == arrival] == [
        (prefix + "head", 60),
        (prefix + "feet", 16),
        (prefix + "neck", 0),
    ]
    for t, _, kind, char, _, subscription in trace.device:
        if kind != "disconnect":
            assert (kind, char, subscription) == ("notify", _NOTIFY, int(t > fault["at_ms"] + 50))


@pytest.mark.parametrize("sid", ["ambient", "ambient:split"])
@pytest.mark.parametrize("instant", [0, 1])
def test_accessory_echoes_and_six_zone_confirmation(sid: str, instant: int) -> None:
    snapshot = wire_store.load(family="ambient")
    trace = wire_contract.timeline(snapshot["scenarios"][sid], snapshot["chars"], instant)
    traffic = dict(enumerate(trace.operations, 1))
    replies = [(i, row) for i, row in enumerate(trace.device, 1) if isinstance(row[1], int)]

    def states(source: int) -> dict:
        return {
            key: value
            for at, trigger, kind, key, value in trace.published
            if trigger == source and at == trace.device[source - 1][0] and kind == "state"
        }

    echoes = [
        (data, states(i))
        for i, (_, trigger, _, _, data, _) in replies
        if traffic[trigger].command in ("massage:levels", "light:raw_rgb")
        and traffic[trigger].payload.hex() != _STATUS
    ]
    assert echoes == [
        ("242382790015ee410d", {"ambient_shoulder_massage": 1}),
        ("24238279003dc6410d", {"ambient_shoulder_massage": 2}),
        ("2423827a0017ef410d", {"ambient_feet_massage": 1}),
        ("2423827a003cc4410d", {"ambient_feet_massage": 2}),
        ("242380f1000071410d", {"under_bed_lights_on": True}),
        ("242380e8000068410d", {}),
        ("242380e900533a410d", {}),
        ("242380ea006a00410d", {"under_bed_lights_rgb": [0, 176, 225]}),
    ]
    for i, (_, trigger, _, _, data, _) in replies:
        op = traffic[trigger]
        if op.payload.hex() == _HEAT:
            frame = bytes.fromhex(data)
            assert (
                frame[:6] == bytes.fromhex("519f02080306") and frame[-1] == sum(frame[:-1]) & 0xFF
            )
            assert states(i) == dict(zip(_ZONES, frame[6:-1], strict=True))
        elif op.command.startswith("number:ambient_") and "_fan=" in op.command:
            key, level = op.command.removeprefix("number:").split("=")
            assert states(i) == {key: int(level)}

    high = [op for op in trace.operations if op.command == _HIGH]
    assert [(op.at_ms - high[0].at_ms, op.payload.hex()) for op in high] == [
        (0, _HEAT),
        (107, "519f010803061e000000000020"),
        (214, _HEAT),
        (1021, _HEAT),
        (4028, _TWO_HOURS),
    ]
    assert [r[4] for _, r in replies if traffic[r[1]].command == _HIGH] == [_COLD, _COLD, _HOT]
    timers = [op for op in trace.operations if op.payload.startswith(b"\x51\x9f\x55")]
    assert [(op.command, op.payload.hex()) for op in timers] == [
        (_HIGH, _TWO_HOURS),
        ("heat:low_power", _TWELVE_HOURS),
    ]
    for timer, expected in zip(timers, (_HOT, "519f020803060a0a0a0a0a0a3f"), strict=True):
        report = next(r for _, r in reversed(replies) if traffic[r[1]].command == timer.command)
        assert (report[4], timer.at_ms - report[0]) == (expected, 3000)
    expired = next(
        r for _, r in replies if traffic[r[1]].command == "heat:expired" and r[4] == _COLD
    )
    assert expired[0] >= timers[-1].at_ms + 43_200_000


@pytest.mark.parametrize(
    ("sid", "replacement"),
    [
        ("ambient", _COLD),
        ("ambient:split", _COLD),
        ("ambient", "519f020803061e000000000020"),  # Right values, wrong checksum.
        ("ambient", "519f020803061e000000000122"),  # Valid checksum, wrong peer zone.
    ],
)
async def test_old_fixed_or_mismatched_heat_never_confirms(
    sid: str, replacement: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    climate = AmbientBed._climate

    def altered(bed: AmbientBed, data: bytes, now_ms: int, notify: Notify) -> None:
        def reply(char: str, frame: bytes) -> None:
            # Only settled levels are misread, so a later change is still confirmed for real.
            hot = frame.hex() == _HOT and bed.pending_heat is None
            if data.hex() == _HEAT and (replacement == _COLD or hot):
                frame = bytes.fromhex(replacement)
            notify(char, frame)

        climate(bed, data, now_ms, reply)

    monkeypatch.setattr(AmbientBed, "_climate", altered)
    scenario, layout = wire_inputs.case(sid)
    captured = await wire_snapshot.capture_scenario(scenario, layout)
    actions = [f"number:{zone}=30" for zone in _ZONES] if replacement == _COLD else [_HIGH]
    for name in actions:
        result = captured["commands"][name]
        assert name in captured["gaps"] and "intended" not in result
        assert (result["status"], result["error"], result["detail"]) == (
            "error",
            "HomeAssistantError",
            "The bed did not confirm all six requested heat levels.",
        )
        assert sum(row[4] for row in result["writes"] if row[3] == _HEAT) == 5
        assert all(not row[3].startswith("519f55") for row in result["writes"])


async def test_original_distinct_split_samples_preserve_the_selected_sides_other_axes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    controls = AmbientBed._controls

    def distinct(bed: AmbientBed, data: bytes, now_ms: int, notify: Notify) -> None:
        if data.hex() == _STATUS:
            notify(_NOTIFY, bytes.fromhex("26259f79aa29100709151700536a0000410a"))
            notify(_NOTIFY, bytes.fromhex("26259f79bb1718000000000000000000410a"))
        else:
            controls(bed, data, now_ms, notify)

    monkeypatch.setattr(AmbientBed, "_controls", distinct)
    scenario, layout = wire_inputs.case("ambient:split")
    captured = await wire_snapshot.capture_scenario(scenario, layout)
    for side, expected in (
        ("left", "26258009aa003c0010000700000000410a13"),
        ("right", "26258009bb003c0018000000000000410a13"),
    ):
        row = captured["commands"][f"number:ambient_{side}_head=60"]
        assert [write[3] for write in row["writes"]] == [_STATUS, expected]


@pytest.mark.parametrize(
    ("sid", "action", "prefix"),
    [
        ("ambient", "number:ambient_feet=24", "24239f79"),
        ("ambient:split", "number:ambient_right_feet=24", "26259f79bb"),
    ],
)
async def test_stale_position_changes_the_preserved_axes_on_replay(
    sid: str, action: str, prefix: str
) -> None:
    snapshot = wire_store.load(family="ambient")
    case = snapshot["scenarios"][sid]
    trace = wire_contract.timeline(case, snapshot["chars"], 0)
    trigger = next(
        i
        for i, op in enumerate(trace.operations, 1)
        if op.command == action and op.payload.hex() == _STATUS
    )
    reports = [r for r in case["info"]["device"] if r[4].startswith(prefix)]
    sample = next(r for r in reports if r[1] == trigger)
    stale = reports[0]
    assert stale[0] < sample[0] and stale[4] != sample[4]
    sample[4] = stale[4]
    failure = await wire_snapshot.replay(snapshot, [sid], require_full=True)
    assert f"command {action} write" in failure[sid]
