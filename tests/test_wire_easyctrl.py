"""EasyCtrl V1.3 (19), frozen A95 vectors and route-level replay assertions."""

from collections import defaultdict

import pytest

from scripts import wire_contract, wire_store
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
    bed = EasyCtrl(300, {RX})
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


def test_latched_control_rejects_repeated_presses_outside_the_capture_deadline() -> None:
    bed = EasyCtrl(111, {RX})
    bed.respond("subscribe", RX, b"", 0, _no_reply)
    bed.respond("write", TX, bytes.fromhex("02" + ALL_DOWN), 0, _no_reply)
    with pytest.raises(ValueError, match="motor refresh"):
        bed.respond("write", TX, bytes.fromhex("03" + ALL_DOWN), 999, _no_reply)
    bed.respond("write", TX, bytes.fromhex("03" + ALL_DOWN), 1000, _no_reply)
    with pytest.raises(ValueError, match="motor refresh"):
        bed.respond("write", TX, bytes.fromhex("04" + ALL_DOWN), 2000, _no_reply)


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
    bed = EasyCtrl(100, {RX})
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


def _body(op: wire_contract.Operation) -> str:
    return op.payload[1:].hex()


@pytest.mark.parametrize("instant", [0, 1])
def test_all_routes_pin_gatt_renewable_release_and_enabled_local_alarms(instant: int) -> None:
    snapshot = wire_store.load(family=FAMILY)
    assert len(snapshot["scenarios"]) == 38
    latency = snapshot["capture"]["write_ms"]
    alarms = 0
    for case in snapshot["scenarios"].values():
        info, commands = case["info"], case["commands"]
        model = int(info["setup"]["entry_data"]["product_type"])
        assert info["receiver"] == "model" and not info.get("gaps")
        assert not info["second"].get("gaps")
        timeline = wire_contract.timeline(case, snapshot["chars"], instant)
        writes: dict[str, list[wire_contract.Operation]] = defaultdict(list)
        assert [
            (op.characteristic, op.kind) for op in timeline.operations if isinstance(op.kind, str)
        ] == [(RX, "notify"), (TX, "notify")]
        for op in timeline.operations:
            if not isinstance(op.kind, str):
                assert op.characteristic == TX and op.kind is False and len(op.payload) == 8
                writes[op.command].append(op)
        if model == 324:
            assert [(op.at_ms, op.payload.hex()) for op in writes["connect"]] == [
                (200, "0002050300000000")
            ]
            assert timeline.device == [[207, 3, "notify", RX, "0082050301000000", 0]]
            assert [207, 1, "state", "under_bed_lights_on", True] in timeline.published
            assert [207, 1, "diagnostic", "status", {"led_status_1": 1}] in timeline.published
        else:
            assert not writes["connect"] and not timeline.device
        assert not any(row[2] == "position" for row in timeline.published)

        for end, elapsed in (("expire", 2000), ("stop", 1375)):
            name = f"lease:{end}"
            row = commands[name]
            moves = writes[name][: row["before_release"]]
            release = writes[name][row["before_release"] :]
            tap, stop = (
                ("01020100000000", "01000100000000")
                if row["call"]["move"]["key"] == "back"
                else (ALL_DOWN, ALL_STOP)
            )
            assert row["ended_ms"] == elapsed
            assert row["call"]["move"]["action"] == "timed_move"
            assert [_body(op) for op in moves] == [tap] * len(moves)
            release_at = elapsed
            if row["call"]["mode"] == "stream":
                refreshes = [op.at_ms - moves[0].at_ms for op in moves]
                expected_refreshes = list(range(0, elapsed, 100))
                # Each stream submits a final refresh at the virtual deadline.
                # Its completed write delays the first release by one ATT write.
                if end == "expire":
                    expected_refreshes.append(elapsed)
                    release_at += latency
                assert refreshes == expected_refreshes
            else:
                assert len(moves) == 1
            burst = (0,) if model in {14, 16, 123} else (0, 20, 40)
            cleanup = list(burst)
            expected = [stop] * len(burst)
            if end == "stop":
                cleanup.extend(burst[-1] + latency + offset for offset in burst)
                expected.extend([ALL_STOP] * len(burst))
            assert [op.at_ms - moves[0].at_ms for op in release] == [
                release_at + delay for delay in cleanup
            ]
            assert [_body(op) for op in release] == expected

        if model == 300:
            flat = writes["preset_flat"]
            assert [_body(op) for op in flat] == [ALL_DOWN, ALL_STOP, ALL_STOP, ALL_STOP]
            assert [op.at_ms - flat[0].at_ms for op in flat] == [0, 100, 120, 140]
            assert [op.payload[0] for op in flat] == list(
                range(flat[0].payload[0], flat[0].payload[0] + 4)
            )
        if model not in {14, 16, 123}:
            assert _body(writes["flat:explicit_stop"][-1]) == ALL_STOP

        if model in {14, 16, 123, 1077, 1091, 1102}:
            assert info["time_controls"] == [] and "alarm:both" not in writes
            continue
        alarms += 1
        assert info["time_controls"] == ["alarm"]
        # 02:40 has passed on Friday in UTC and is still ahead on Thursday
        # in Kathmandu. The two literals exercise both E-ALARM mask branches.
        countdown, mask = (("db4b0100", "24"), ("b4040000", "11"))[instant]
        for name, mode in (("both", "04"), ("motor", "02"), ("massage", "01"), ("quiet", "00")):
            schedule = writes[f"alarm:{name}"]
            assert [_body(op) for op in schedule[:-2]] == (
                [] if name == "both" else ["01120400000000"]
            )
            armed, action = schedule[-2:]
            assert (_body(armed), _body(action)) == (
                f"011004{countdown}",
                f"011104{mode}{mask}0000",
            )
            assert action.at_ms - armed.at_ms == 150 + latency
        assert [_body(op) for op in writes["alarm:disable"]] == ["01120400000000"]
        assert [_body(op) for op in writes["sleep:max_duration"]] == [
            "014104201c0000",
            "01420403000000",
            "01430400000000",
        ]
        assert not writes["alarm:never_repeat"] and commands["alarm:never_repeat"]["intended"]
    assert alarms == 32


def test_named_split_axes_and_controls_use_their_reported_opcodes() -> None:
    snapshot = wire_store.load(family=FAMILY)

    def writes(model: int) -> dict[str, list[str]]:
        case = snapshot["scenarios"][f"{FAMILY}:{model}"]
        timeline = wire_contract.timeline(case, snapshot["chars"], 0)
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
