"""EasyCtrl V1.3–1.4, frozen vectors and route-level replay assertions."""

from collections import defaultdict
from dataclasses import replace

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.easyctrl import EasyCtrl, build

FAMILY = "easyctrl"
SERVICE = "6e403587-b5a3-f393-e0a9-e50e24dcca9e"
TX = "6e403588-b5a3-f393-e0a9-e50e24dcca9e"
RX = "6e403589-b5a3-f393-e0a9-e50e24dcca9e"
ALL_DOWN = "01110100000000"
ALL_STOP = "01010000000000"


def _no_reply(_uuid: str, _data: bytes) -> None:
    pytest.fail("unexpected EasyCtrl reply")


@pytest.mark.parametrize("duration", [0, 100, 400, 401, 1000])
def test_model_300_a95_f1_always_releases_with_three_incrementing_stops(duration: int) -> None:
    bed = EasyCtrl(300)
    bed.respond("subscribe", RX, b"", 0, _no_reply)
    bed.respond("write", TX, bytes.fromhex("0201110100000000"), 0, _no_reply)

    with pytest.raises(ValueError, match="KEEP is unavailable"):
        bed.respond("write", TX, bytes.fromhex("0301030000000000"), duration, _no_reply)

    for offset, frame in (
        (0, "0301010000000000"),
        (20, "0401010000000000"),
        (40, "0501010000000000"),
    ):
        bed.respond("write", TX, bytes.fromhex(frame), duration + offset, _no_reply)
    bed.respond("before", "-", b"", duration + 47, _no_reply)
    assert bed.held is None
    assert bed.sequence == 5


def test_latched_press_and_incomplete_release_cannot_be_hidden_by_another_command() -> None:
    bed = EasyCtrl(111)
    bed.respond("subscribe", RX, b"", 0, _no_reply)
    bed.respond("write", TX, bytes.fromhex("02" + ALL_DOWN), 0, _no_reply)
    with pytest.raises(ValueError, match="motor refresh"):
        bed.respond("write", TX, bytes.fromhex("03" + ALL_DOWN), 1000, _no_reply)
    with pytest.raises(ValueError, match="without STOP"):
        bed.respond("before", "-", b"", 1000, _no_reply)
    with pytest.raises(ValueError, match="held motor"):
        bed.respond("write", TX, bytes.fromhex("0301100300000000"), 1000, _no_reply)
    bed.respond("write", TX, bytes.fromhex("03" + ALL_STOP), 1000, _no_reply)
    with pytest.raises(ValueError, match="incomplete EasyCtrl release"):
        bed.respond("write", TX, bytes.fromhex("0401100300000000"), 1020, _no_reply)
    with pytest.raises(ValueError, match="20 ms"):
        bed.respond("write", TX, bytes.fromhex("04" + ALL_STOP), 1019, _no_reply)


async def test_no_response_writer_and_status_role_are_both_required() -> None:
    scenario, layout = wire_inputs.case("easyctrl:324:indicate")
    route = Route(FAMILY, None, "not a model selector", layout, scenario.entry_data)
    assert build(route) is not None
    assert build(replace(route, variant="other")) is None
    assert build(replace(route, layout={"services": {SERVICE: [TX], "other": [RX]}})) is None
    layout["properties"] = {"*": ["write-without-response", "indicate"]}
    assert build(route) is not None
    layout["properties"][RX] = []
    assert build(route) is None
    layout["properties"] = {TX: ["write"], RX: ["notify"]}
    assert build(route) is None
    refused = await wire_snapshot.capture_scenario(scenario, layout, family=FAMILY)
    for delta in ({}, refused["second"]["commands"]):
        rows = {**refused["commands"], **delta}
        assert rows["connect"]["error"] == "BedNotConnectedError"
        assert "no-response write and notification channels" in rows["connect"]["detail"]
        assert not any(row.get("writes") for row in rows.values())


def test_led_query_reads_current_model_324_state_on_the_status_role() -> None:
    route = Route(
        FAMILY,
        None,
        "arbitrary-label",
        {
            "services": {SERVICE: [TX, RX]},
            "properties": {TX: ["write-without-response"], RX: ["indicate"]},
        },
        {"product_type": "324"},
    )
    recipe = build(route)
    assert recipe is not None and isinstance(recipe.bed, EasyCtrl)
    bed = recipe.bed
    assert build(Route(FAMILY, None, "arbitrary-label", {}, route.entry_data)) is None
    assert (
        build(Route(FAMILY, None, "arbitrary-label", route.layout, {"product_type": "999"})) is None
    )
    assert recipe.timed_lease
    events: list[str] = []

    def notify(uuid: str, data: bytes) -> None:
        assert uuid == RX
        events.append(data.hex())

    query = bytes.fromhex("0002050300000000")
    with pytest.raises(ValueError, match="Wrong service"):
        bed.respond_gatt("subscribe", "other", RX, b"", 0, notify)
    with pytest.raises(ValueError, match="unexpected EasyCtrl GATT operation"):
        bed.respond("write", TX, query, 200, notify)
    bed.respond("subscribe", RX, b"", 0, notify)
    bed.respond("write", TX, query, 200, notify)
    bed.respond("write", TX, bytes.fromhex("0201010580ffffff"), 210, notify)
    bed.respond("write", TX, query, 220, notify)
    bed.respond("write", TX, bytes.fromhex("0301000580ffffff"), 230, notify)
    bed.respond("write", TX, query, 240, notify)
    assert events == ["0082050300000000", "0082050301000000", "0082050300000000"]


def test_write_only_receiver_applies_timers_memory_and_persisted_light() -> None:
    bed = EasyCtrl(100)
    bed.respond("subscribe", RX, b"", 0, _no_reply)

    def write(frame: str, now: int) -> None:
        bed.respond("write", TX, bytes.fromhex(frame), now, _no_reply)

    # V7's mode and 600-second parameter, with this session's counter.
    with pytest.raises(ValueError, match="parameter 601"):
        write("0201010259020000", 100)
    write("0201010258020000", 100)
    bed.respond("before", "-", b"", 600_099, _no_reply)
    assert bed.massage == (0x201, 600_100)
    bed.respond("before", "-", b"", 600_100, _no_reply)
    assert bed.massage is None

    for frame in ("0301030300000000", "0401100300000000", "0501020300000000", "0601110300000000"):
        write(frame, 600_101)
    assert bed.memory == {1: 0x303}
    assert bed.target == 0x303

    write("0701010578563412", 600_118)  # V4 RGB ordering.
    write("000301110a000000", 600_125)  # V6 delay setting.
    with pytest.raises(ValueError, match="must follow the delay setting"):
        write("08010f0578563412", 600_244)
    write("08010f0578563412", 600_245)
    assert bed.saved_color == 0x12345678
    write("09011004db4b0100", 600_300)
    with pytest.raises(ValueError, match="follow its countdown"):
        write("0a01110404550000", 600_449)
    with pytest.raises(ValueError, match="timer action"):
        write("0a01120400000000", 600_450)
    write("0a01110404550000", 600_450)
    assert bed.wake is not None and bed.wake.action == 0x5504
    assert bed.wake.deadline_ms == 600_300 + 84_955_000
    write("0b01120400000000", 600_460)
    assert bed.wake is None


def test_v1_v2_cached_motor_and_v11_memory_wrap() -> None:
    bed = EasyCtrl(324)
    bed.respond("subscribe", RX, b"", 0, _no_reply)
    for at in (0, 100):
        bed.respond("write", TX, bytes.fromhex("0201010100000000"), at, _no_reply)
    with pytest.raises(ValueError, match="serial"):
        bed.respond("write", TX, bytes.fromhex("0301010100000000"), 200, _no_reply)
    with pytest.raises(ValueError, match="held motor"):
        bed.respond("write", TX, bytes.fromhex("0002050300000000"), 200, _no_reply)
    for at in (200, 220, 240):
        bed.respond("write", TX, bytes.fromhex("0301000100000000"), at, _no_reply)
    bed.respond("before", "-", b"", 247, _no_reply)
    bed.sequence = 255  # V11's explicit counter precondition.
    bed.respond("write", TX, bytes.fromhex("0001150300000000"), 254, _no_reply)
    assert bed.sequence == 0


def test_refusal_requires_the_specific_missing_control_and_error() -> None:
    storage = EasyCtrl(14)
    rgb = EasyCtrl(100)
    detail = "Choose a control, value and duration supported by this EasyCtrl model."
    error = "ServiceValidationError"
    assert storage.intended("lights_off", error, detail, declared=False)
    assert storage.intended("lights_on", error, detail, declared=False) is None
    assert storage.intended("lights_off", error, detail, declared=True) is None
    assert storage.intended("lights_off", error, "changed", declared=False) is None
    assert rgb.intended("lights_off", error, detail, declared=False) is None
    assert rgb.intended("head_up", error, detail, declared=False) is None


def _body(op: wire_contract.Operation) -> str:
    return op.payload[1:].hex()


type _Writes = dict[str, list[wire_contract.Operation]]


def _check_leases(model: int, commands: dict, writes: _Writes, latency: int) -> None:
    for end, elapsed in (("expire", 2000), ("stop", 1375)):
        name = f"lease:{end}"
        row = commands[name]
        tap, stop = (
            ("01020100000000", "01000100000000")
            if row["call"]["move"]["key"] == "back"
            else (ALL_DOWN, ALL_STOP)
        )
        assert row["ended_ms"] == elapsed
        assert row["call"]["move"]["action"] == "timed_move"
        assert (row["call"]["duration_ms"], row["call"]["renew_after_ms"]) == (1200, 800)
        # Cancellation can run after the first STOP at the same timestamp.
        # Split by the actual opcode, independently of the callback ordinal.
        presses = sum(_body(op) == tap for op in writes[name])
        moves, release = writes[name][:presses], writes[name][presses:]
        assert len({op.payload for op in moves}) == 1 and _body(moves[0]) == tap
        release_at = elapsed
        if row["call"]["mode"] == "stream":
            refreshes = [op.at_ms - moves[0].at_ms for op in moves]
            expected_refreshes = list(range(0, elapsed, 100))
            # At these two starts the binary64 renewal deadline falls
            # just after the nominal 2 s refresh. Both round to 2000 ms.
            if end == "expire" and model in (103, 106):
                expected_refreshes.append(elapsed)
                release_at += latency
            assert refreshes == expected_refreshes
            assert row["before_release"] == (21 if end == "expire" else 14)
        else:
            assert len(moves) == row["before_release"] == 1
        burst = (0,) if model in {14, 16, 123} else (0, 20, 40)
        explicit = (0,) if model == 325 else burst
        cleanup = list(burst)
        expected = [stop] * len(burst)
        if end == "stop":
            cleanup.extend(burst[-1] + latency + offset for offset in explicit)
            expected.extend([ALL_STOP] * len(explicit))
        assert [op.at_ms - moves[0].at_ms for op in release] == [
            release_at + delay for delay in cleanup
        ]
        assert [_body(op) for op in release] == expected
        cached = row["call"]["mode"] == "stream" and (tap != ALL_DOWN or model in {324, 325})
        serial = moves[0].payload[0]
        expected_serials = [serial + 1 if cached else serial + 1 + i for i in range(len(burst))]
        if end == "stop":
            last = expected_serials[-1]
            expected_serials.extend(last + 1 + i for i in range(len(explicit)))
        assert [op.payload[0] for op in release] == [n % 256 for n in expected_serials]


def _check_flat(model: int, writes: _Writes) -> None:
    if model == 300:
        flat = writes["preset_flat"]
        assert [(op.at_ms, op.payload.hex()) for op in flat] == [
            (0, "0201110100000000"),
            (100, "0301010000000000"),
            (120, "0401010000000000"),
            (140, "0501010000000000"),
        ]
    elif model in {102, 105, 108, 111, 114, 115, 116, 117, 118, 119, 220}:
        assert [_body(op) for op in writes["preset_flat"]] == [ALL_DOWN]
    elif model not in {14, 16, 123}:
        flat = writes["preset_flat"]
        assert [_body(op) for op in flat] == [ALL_DOWN] + ["01030000000000"] * 3
        assert [op.at_ms - flat[0].at_ms for op in flat] == [0, 150, 207, 264]
        assert len({op.payload[0] for op in flat[1:]}) == 1
    if model not in {14, 16, 123}:
        assert _body(writes["flat:explicit_stop"][-1]) == ALL_STOP


def _check_alarm(model: int, commands: dict, writes: _Writes, latency: int, instant: int) -> None:
    # 02:40 has passed on Friday in UTC and is still ahead on Thursday
    # in Kathmandu. The two literals exercise both E-ALARM mask branches.
    countdown, usual_mask = (("db4b0100", "24"), ("b4040000", "11"))[instant]
    for name, mode in (("both", "04"), ("motor", "02"), ("massage", "01"), ("quiet", "00")):
        schedule = writes[f"alarm:{name}"]
        assert [_body(op) for op in schedule[:-2]] == ([] if name == "both" else ["01120400000000"])
        armed, action = schedule[-2:]
        mask = ("55", "56")[instant] if model == 300 and name == "both" else usual_mask
        assert (_body(armed), _body(action)) == (
            f"011004{countdown}",
            f"011104{mode}{mask}0000",
        )
        assert action.at_ms - armed.at_ms == (200 if model == 325 else 150) + latency
    assert [_body(op) for op in writes["alarm:disable"]] == ["01120400000000"]
    assert [_body(op) for op in writes["sleep:max_duration"]] == [
        "014104201c0000",
        "01420403000000",
        "01430400000000",
    ]
    if model == 325:
        armed, action = writes["alarm:without_weekdays"]
        assert (_body(armed), _body(action)) == (f"011004{countdown}", "01110400000000")
        assert action.at_ms - armed.at_ms == 200 + latency
    else:
        assert not writes["alarm:never_repeat"] and commands["alarm:never_repeat"]["intended"]


@pytest.mark.parametrize("instant", [0, 1])
def test_all_routes_pin_gatt_renewable_release_and_enabled_local_alarms(instant: int) -> None:
    snapshot = wire_store.load(family=FAMILY)
    assert len(snapshot["scenarios"]) == 40
    latency = snapshot["capture"]["write_ms"]
    alarms = 0
    for sid, case in snapshot["scenarios"].items():
        wire_store.require_full(case)
        info = case["info"]
        commands = dict(
            wire_contract.ordered(case["commands"], info["second"]["commands"] if instant else {})
        )
        model = int(info["setup"]["entry_data"]["product_type"])
        assert info["receiver"] == "model" and not info.get("gaps")
        assert not info["second"].get("gaps")
        timeline = wire_contract.timeline(case, snapshot["chars"], instant)
        writes: _Writes = defaultdict(list)
        subscriptions = [(RX, "notify")]
        if sid != "easyctrl:324:indicate":
            subscriptions.append((TX, "notify"))
        assert [
            (op.characteristic, op.kind) for op in timeline.operations if isinstance(op.kind, str)
        ] == subscriptions * (2 if sid in {"easyctrl:324", "easyctrl:325"} else 1)
        for op in timeline.operations:
            if not isinstance(op.kind, str):
                assert op.characteristic == TX and op.kind is False and len(op.payload) == 8
                writes[op.command].append(op)
        if model in {324, 325}:
            assert [(op.at_ms, op.payload.hex()) for op in writes["connect"]] == [
                (200, "0002050300000000")
            ]
            initial = sid in {"easyctrl:324", "easyctrl:325"}
            assert timeline.device[0] == [
                207,
                len(subscriptions) + 1,
                "notify",
                RX,
                "0082050301000000" if initial else "0082050300000000",
                0,
            ]
            assert [207, 1, "state", "under_bed_lights_on", initial] in timeline.published
            assert [
                207,
                1,
                "diagnostic",
                "status",
                {"led_status_1": int(initial)},
            ] in timeline.published
            assert len(timeline.device) == (3 if initial else 1)
        else:
            assert not writes["connect"] and not timeline.device
        assert not any(row[2] == "position" for row in timeline.published)

        _check_leases(model, commands, writes, latency)
        _check_flat(model, writes)
        if model in {14, 16, 123, 1077, 1091, 1102}:
            assert info["time_controls"] == [] and "alarm:both" not in writes
        else:
            assert info["time_controls"] == ["alarm"]
            _check_alarm(model, commands, writes, latency, instant)
            alarms += 1
    assert alarms == 34


@pytest.mark.parametrize("instant", [0, 1])
def test_named_split_axes_and_controls_use_their_reported_opcodes(instant: int) -> None:
    snapshot = wire_store.load(family=FAMILY)

    def writes(model: int) -> dict[str, list[str]]:
        case = snapshot["scenarios"][f"{FAMILY}:{model}"]
        timeline = wire_contract.timeline(case, snapshot["chars"], instant)
        bodies: dict[str, list[str]] = defaultdict(list)
        for op in timeline.operations:
            if op.kind is False:
                bodies[op.command].append(_body(op))
        return bodies

    split = writes(121)
    for axis, movement, stop in (
        ("left_back_head", "0101", "0001"),
        ("left_legs", "0501", "0401"),
        ("right_back_head", "0901", "0801"),
        ("right_legs", "0d01", "0c01"),
        ("both_back_head", "1401", "0100"),
        ("both_legs", "1801", "0100"),
    ):
        hold = split[f"hold_{axis}_up"]
        assert hold[0] == f"01{movement}00000000"
        assert hold[-3:] == [f"01{stop}00000000"] * 3

    swing = writes(124)
    for label, opcode in (
        ("switch:easyctrl_swing=on", "6f"),
        ("switch:easyctrl_swing=off", "60"),
        ("button:easyctrl_swing_up", "68"),
        ("button:easyctrl_swing_down", "69"),
        ("select:easyctrl_swing_timer=10", "6c"),
        ("select:easyctrl_swing_timer=20", "6d"),
        ("select:easyctrl_swing_timer=30", "6e"),
    ):
        assert swing[label] == [f"01{opcode}0200000000"]
    assert swing["select:easyctrl_head_mode=mode_1"] == ["01010208070000", "01110205000000"]
    assert swing["number:easyctrl_foot_power=2"] == ["01120208000000"]

    sleep = writes(312)
    for label, opcode in (("sleep", "80"), ("sleep_left", "90"), ("sleep_right", "91")):
        assert sleep[f"button:easyctrl_{label}"] == [f"01{opcode}0300000000"]
    assert sleep["memory_program_3"] == ["01140300000000"]
    assert sleep["memory_recall_3"] == ["01150300000000"]
    assert writes(324)["light_color_with_level"] == ["01010578563412"]


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("model", [324, 325])
def test_loss_preserves_control_serial_and_requeries_the_light(instant: int, model: int) -> None:
    snapshot = wire_store.load(family=FAMILY)
    case = snapshot["scenarios"][f"easyctrl:{model}"]
    info = case["info"]
    rows = dict(
        wire_contract.ordered(case["commands"], info["second"]["commands"] if instant else {})
    )
    stream = wire_contract.timeline(case, snapshot["chars"], instant)
    fault = rows["fault:link_loss"]
    start = fault["at_ms"]
    assert (fault["error"], fault["elapsed_ms"]) == ("ConnectionError", 200)
    assert fault["intended"]
    writes = [op for op in stream.operations if op.at_ms >= start - 7]
    off, press, refresh, status, writer, query, on = writes
    color = "78563412" if model == 324 else "80ffffff"
    assert _body(off) == f"010005{color}"
    assert (press.at_ms, refresh.at_ms) == (start, start + 100)
    assert press.payload == refresh.payload and _body(press) == "01010100000000"
    assert [op.payload[0] for op in (press, on)] == [off.payload[0] + 1, off.payload[0] + 2]
    lost = start + 155
    assert stream.device[1] == [lost, "before:fault:link_loss", "disconnect", "-", "", "link_loss"]
    assert [lost, 2, "state", "under_bed_lights_on", None] in stream.published
    assert (status.at_ms, writer.at_ms) == (start + 200, start + 200)
    assert (query.at_ms, query.payload.hex()) == (start + 400, "0002050300000000")
    assert stream.device[2] == [
        start + 407,
        len(stream.operations) - 1,
        "notify",
        RX,
        "0082050300000000",
        2,
    ]
    assert [start + 407, 3, "diagnostic", "status", {"led_status_1": 0}] in stream.published
    assert [start + 407, 3, "state", "under_bed_lights_on", False] in stream.published
    assert _body(on) == f"010105{color}"
    assert [start + 414, 3, "state", "under_bed_lights_on", True] in stream.published


async def test_replay_rejects_a_stale_led_reply_on_the_new_link() -> None:
    snapshot = wire_store.load(family=FAMILY)
    sid = "easyctrl:324"
    assert await wire_snapshot.replay(snapshot, [sid], require_full=True) == {}
    reports = snapshot["scenarios"][sid]["info"]["device"]
    assert reports[-1][4] != reports[0][4]
    reports[-1][4] = reports[0][4]
    failures = await wire_snapshot.replay(snapshot, [sid], require_full=True)
    assert "published at" in failures[sid]
