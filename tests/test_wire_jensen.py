"""Independent Adjustable Sleep vectors and both captured lease endings."""

import pytest

from scripts import wire_contract, wire_snapshot, wire_store
from scripts.wire_beds import jensen
from scripts.wire_beds.jensen import _JmcBed, _LinonBed
from scripts.wire_inputs import case

_QUERY = "10ff00000000"
_STOP = "100000000000"


def _uuid(short: str) -> str:
    return f"0000{short}-0000-1000-8000-00805f9b34fb"


def test_jmc_rejects_wrong_pin_and_holds_its_stopped_position() -> None:
    bed = _JmcBed("3060", push_reports=False)
    reports: list[str] = []

    def report(uuid: str, data: bytes) -> None:
        assert uuid == _uuid("1111")
        reports.append(data.hex())

    def write(data: str, at_ms: int = 0) -> None:
        assert bed.respond("write", _uuid("1111"), bytes.fromhex(data), at_ms, report) == b""

    with pytest.raises(ValueError, match="requires the notification subscription"):
        write("1e03000600")
    bed.respond("subscribe", _uuid("1111"), b"", 0, report)
    with pytest.raises(ValueError, match="before PIN"):
        write(_QUERY)
    with pytest.raises(ValueError, match="four decimal digits"):
        write("1e33303630")
    write("1e03000601")
    write(_QUERY)
    write("0a00000000")
    assert reports == ["1e00"]

    write("1e03000600")
    write("0a00000000")
    write("101100000000")
    write(_QUERY, 5000)
    write(_STOP, 5000)
    write(_QUERY, 10000)
    assert reports[1:] == [
        "1e01",
        "0a00110001",
        "10115c766874",
        "10ff2577ca73",
        "10002577ca73",
        "10ff2577ca73",
    ]
    with pytest.raises(ValueError, match="Unexpected JMC400 movement frame"):
        write("103300000000", 10000)
    with pytest.raises(ValueError, match="Unexpected JMC400 movement frame"):
        write("104000000000", 10000)  # No hardware slot on this box.
    bed.respond("disconnect", "-", b"", 10000, report)
    with pytest.raises(ValueError, match="before PIN"):
        write("100100000000", 10000)


def test_only_the_expected_failures_are_explained() -> None:
    local = _JmcBed("3060", push_reports=False)
    device = _JmcBed("3060", push_reports=False, device_memory=True)
    detail = "Jensen memory slot 1 has not been saved yet"
    assert local.intended("memory_recall_1", "ValueError", detail, declared=True)
    assert not local.intended("memory:recall_saved_1", "ValueError", detail, declared=True)
    assert not local.intended("memory_recall_1", "ValueError", "invalid position", declared=True)
    assert not device.intended("memory_recall_1", "ValueError", detail, declared=True)
    assert device.intended("massage_toggle", "unsupported", "", declared=True)
    assert not local.intended("massage_toggle", "unsupported", "", declared=True)
    assert not device.intended("massage_toggle", "timeout", "", declared=True)


def test_linon_stop_is_service_scoped_and_never_emits_a_reply() -> None:
    bed = _LinonBed()

    def operate(action: str, service: str, uuid: str, data: str = "") -> bytes:
        def unexpected_reply(_: str, __: bytes) -> None:
            pytest.fail("LinOn emitted a GATT reply")

        return bed.respond_gatt(
            action,
            _uuid(service),
            _uuid(uuid),
            bytes.fromhex(data),
            0,
            unexpected_reply,
        )

    operate("write", "abcb", "01ac", "01")
    operate("write", "c258", "bae9", "01")
    with pytest.raises(ValueError, match="Unexpected LinOn write"):
        operate("write", "c258", "bae9", "ff")
    with pytest.raises(ValueError, match="Unexpected LinOn write"):
        operate("write", "abcb", "a8e0", "010000")
    with pytest.raises(ValueError, match="Unexpected LinOn read"):
        operate("read", "c258", "143d")
    operate("write", "abcb", "01ac", "ff")
    assert bed.motion == {_uuid("c258"): "down"}
    operate("write", "c258", "01ac", "ff")
    assert not bed.motion
    operate("write", "d07b", "a8e0", "010000")
    assert bed.light
    operate("write", "d07b", "a8e0", "000000")
    assert not bed.light


@pytest.mark.parametrize(
    ("sid", "response", "pin", "push_reports"),
    [
        ("jensen", False, "1e03000600", True),
        ("jensen:props_write", True, "1e03000600", True),
        ("jensen:props_wwr", False, "1e02000408", False),
    ],
)
@pytest.mark.parametrize("instant", [0, 1])
def test_jmc_session_seek_and_saved_favourite(
    sid: str,
    response: bool,
    pin: str,
    push_reports: bool,
    instant: int,
) -> None:
    snapshot = wire_store.load(family="jensen")
    scenario = snapshot["scenarios"][sid]
    info = scenario["info"]
    delta = info["second"] if instant else {}
    commands = dict(wire_contract.ordered(scenario["commands"], delta.get("commands", {})))
    timeline = wire_contract.timeline(scenario, snapshot["chars"], instant)

    def writes(name: str) -> list[tuple[int, str]]:
        return [
            (op.at_ms - commands[name]["at_ms"], op.payload.hex())
            for op in timeline.operations
            if op.command == name and op.kind is response
        ]

    def reports(name: str) -> list[str]:
        return [
            frame
            for _, index, kind, _, frame, *_ in timeline.device
            if kind == "notify" and timeline.operations[index - 1].command == name
        ]

    assert info["receiver"] == "model"
    assert info["time_controls"] == [] and not delta.get("gaps", info.get("gaps"))
    assert timeline.operations[0].kind == "notify"
    assert writes("connect") == [(0, pin), (7, _QUERY), (14, "0a00000000")]
    assert reports("connect") == ["1e01", "10ff5c766874", "0a00110001"]
    assert writes("link:refresh_pin") == [(0, pin)]
    assert reports("link:refresh_pin") == ["1e01"]
    assert timeline.operations[-1].kind == "unnotify"
    if sid == "jensen":
        fault = commands["fault:link_loss"]
        assert fault["intended"] and fault["elapsed_ms"] == 307
        assert writes("fault:link_loss") == [(0, "100100000000")]
        assert [row[0] - fault["at_ms"] for row in timeline.device if row[2] == "disconnect"] == [
            175
        ]
        reconnect = "reconnect:fault:link_loss"
        assert commands[reconnect]["handles"] == [[258, _uuid("1111")]]
        assert writes(reconnect) == writes("connect")
        assert reports(reconnect) == ["1e01", "10ffa4763075", "0a00110001"]
        assert writes("after_reconnect:recall")[0] == (0, "100430753075")
        assert reports("after_reconnect:recall")[-2:] == ["10ff30753075"] * 2
        for slot, pose in ((2, "3a76d773"), (3, "c2763075"), (4, "9d763075")):
            save = f"memory:save_{slot}"
            recall = f"after_reconnect:recall_{slot}"
            assert commands[save]["call"]["args"] == commands[recall]["call"]["args"] == [slot]
            assert reports(save) == ["10ff" + pose]
            assert [frame for _, frame in writes(recall) if frame.startswith("1004")] == [
                "1004" + pose
            ]
            assert reports(recall)[-2:] == ["10ff" + pose] * 2
        # 2.0.37 TV010, TV007 and TV011, after rebinding the characteristic.
        for name, frame in (
            ("motion:head_up_foot_down", "102100000000"),
            ("motion:head_down_foot_up", "101200000000"),
            ("motion:both_down", "102200000000"),
        ):
            assert writes(name) == [(307 * i, frame) for i in range(4)] + [(928, _STOP)]

    assert writes("position_back_50")[0] == (0, "1004c2763075")
    assert writes("position_legs_50")[0] == (0, "1004c276f473")
    seek = reports("position_back_50")
    assert seek[0] == "100430753075"
    assert seek[-2:] == ["10ffc2763075"] * 2
    assert len({report[4:] for report in seek}) > 3
    assert ("1000c2763075" in seek) is push_reports
    if not push_reports:
        assert writes("position_back_50")[1] == (3007, _QUERY)
        assert all(frame.startswith("10ff") for frame in seek[1:])
    rejected = commands["memory_recall_1"]
    assert rejected["status"] == "error" and rejected["intended"]
    assert rejected["detail"] == "Jensen memory slot 1 has not been saved yet"
    assert not writes("memory_recall_1")
    assert writes("memory_program_1") == [(0, _QUERY)]
    assert reports("memory_program_1") == reports("memory:read_recalled_1") == ["10ff30753075"]
    # TV068, TV083 and TV078. The accessories only publish commanded levels.
    for command, payload, key, level in (
        ("massage_head_3", "120305000000", "massage_head_intensity", 3),
        ("massage_foot_0", "120a00000000", "massage_foot_intensity", 0),
        ("lights_off", "130200000032", "light_level", 0),
        ("fan_level_10", "140a00000050", "fan_level", 10),
    ):
        assert writes(command) == [(0, payload)] and not reports(command)
        assert [
            value
            for at, _, kind, field, value in timeline.published
            if at == commands[command]["at_ms"] + 7 and kind == "state" and field == key
        ] == [level]
    assert writes("memory:recall_saved_1")[:4] == [
        (0, "120000000000"),
        (807, "140000000050"),
        (1614, "130200000032"),
        (2421, "100430753075"),
    ]
    assert [frame for _, frame in writes("motion:interrupt_flat")] == ["108100000000"] * 3 + [
        _STOP
    ] * 2
    assert reports("motion:interrupt_flat")[-1] == "10009d763075"


@pytest.mark.parametrize("instant", [0, 1])
def test_jmc_hold_reports_motion_until_release_and_publishes_both_axes(instant: int) -> None:
    snapshot = wire_store.load(family="jensen")
    for sid, scenario in snapshot["scenarios"].items():
        info = scenario["info"]
        if info["bed_type"] != "jensen":
            continue
        wire_store.require_full(scenario)
        stream = wire_contract.timeline(scenario, snapshot["chars"], instant)
        delta = info["second"] if instant else {}
        commands = dict(wire_contract.ordered(scenario["commands"], delta.get("commands", {})))
        response = sid == "jensen:props_write"
        assert info["setup"]["gatt"]["services"] == [[_uuid("1234"), [_uuid("1111")]]]
        assert all(op.characteristic == _uuid("1111") for op in stream.operations)
        assert all(
            op.kind in ("notify", "unnotify") or op.kind is response for op in stream.operations
        )
        # The app sends one STOP on release. An explicit HA STOP also calls stop_all.
        for end, deadline, pulses, stops in (("expire", 2000, 7, 1), ("stop", 1375, 5, 2)):
            name = f"lease:{end}"
            row = commands[name]
            assert row["call"]["mode"] == "stream" and row["call"]["renew_after_ms"] == 800
            assert (row["ended_ms"], row["before_release"]) == (deadline, pulses)
            assert [
                (op.at_ms - row["at_ms"], op.payload.hex())
                for op in stream.operations
                if op.command == name
            ] == [
                *((307 * i, "100200000000") for i in range(pulses)),
                *((deadline + 7 * i, _STOP) for i in range(stops)),
            ]
            replies = [
                frame
                for _, trigger, kind, _, frame, *_ in stream.device
                if kind == "notify" and stream.operations[trigger - 1].command == name
            ]
            assert [frame[:4] for frame in replies] == ["1002"] * pulses + ["1000"] * stops
            heights = [int.from_bytes(bytes.fromhex(frame[4:8]), "little") for frame in replies]
            assert heights == sorted(heights, reverse=True) and heights[-1] < heights[0]
            assert len({frame[8:] for frame in replies}) == 1
        assert [
            frame
            for _, trigger, kind, _, frame, *_ in stream.device
            if kind == "notify"
            and stream.operations[trigger - 1].command
            in {"motion:read_after_leases", "motion:read_at_rest"}
        ] == ["10ff" + replies[-1][4:]] * 2

        # Device ordinals tie each publication to its actual request or delayed push.
        expected = []
        for n, (at, trigger, kind, uuid, frame, *_) in enumerate(stream.device, 1):
            if kind != "notify" or not frame.startswith("10"):
                continue
            request = stream.operations[trigger - 1]
            assert request.characteristic == uuid and request.payload[0] == 0x10
            assert (frame[2:4] == "ff") == (request.payload.hex() == _QUERY)
            assert (at - request.at_ms) % 500 == 7
            raw = bytes.fromhex(frame)
            head = int.from_bytes(raw[2:4], "little")
            foot = int.from_bytes(raw[4:], "little")
            expected.extend(
                [
                    [at, n, "position", "back", pytest.approx((head - 30000) * 100 / 804)],
                    [at, n, "position", "legs", pytest.approx((30000 - foot) * 100 / 631)],
                ]
            )
        assert [row for row in stream.published if row[2] == "position"] == expected


@pytest.mark.parametrize("instant", [0, 1])
def test_jmc_targets_use_the_saved_slot_or_the_latest_other_axis(instant: int) -> None:
    """A frozen target from another slot or an earlier report is still wrong."""
    snapshot = wire_store.load(family="jensen")
    for scenario in snapshot["scenarios"].values():
        if scenario["info"]["bed_type"] != "jensen":
            continue
        stream = wire_contract.timeline(scenario, snapshot["chars"], instant)
        commands = scenario["commands"]
        slots: dict[int, str] = {}
        reports = (
            event
            for event in stream.device
            if isinstance(event[1], int) and event[2] == "notify" and event[4].startswith("10")
        )
        report = next(reports, None)
        pose = ""
        for number, op in enumerate(stream.operations, 1):
            # A query reply can arrive at the next write's exact timestamp.
            while report and report[0] <= op.at_ms and report[1] < number:
                pose = report[4][4:]
                source = stream.operations[report[1] - 1].command
                save = commands[source]["call"]
                if save.get("method") == "program_memory" and report[4].startswith("10ff"):
                    slots[save["args"][0]] = pose
                report = next(reports, None)
            if not op.payload.startswith(b"\x10\x04"):
                continue
            call = commands[op.command]["call"]
            if call["method"] == "preset_memory":
                target = slots[call["args"][0]]
            else:
                assert call["method"] == "set_motor_position"
                axis, percent = call["args"]
                assert percent == 50 and axis in {"back", "legs"}
                # The measured limits in #631 give 30402 for the head and 29684 for the foot.
                target = "c276" + pose[4:] if axis == "back" else pose[:4] + "f473"
            assert op.payload.hex() == "1004" + target


@pytest.mark.parametrize("instant", [0, 1])
def test_first_slider_reads_the_other_axis_after_missed_startup_reports(instant: int) -> None:
    snapshot = wire_store.load(family="jensen")
    case = snapshot["scenarios"]["jensen:config_timeout"]
    stream = wire_contract.timeline(case, snapshot["chars"], instant)
    assert case["info"]["setup"]["environment"]["disable_angle_sensing"]
    assert not case["info"].get("gaps")
    # Two five-second timeouts. Without a cached pose the slider must read
    # both axes, then include the newly reported foot value unchanged.
    assert [(op.at_ms, op.command, op.payload.hex()) for op in stream.operations[1:6]] == [
        (0, "connect", "1e03000600"),
        (7, "connect", _QUERY),
        (5014, "connect", "0a00000000"),
        (10021, "position_back_50", _QUERY),
        (10028, "position_back_50", "1004c2766874"),
    ]
    assert [(e[0], e[4]) for e in stream.device[:2]] == [
        (7, "1e01"),
        (10028, "10ff5c766874"),
    ]
    assert [op.payload.hex() for op in stream.operations if op.command == "preset_flat"] == [
        "108100000000"
    ] * 4


@pytest.mark.parametrize("instant", [0, 1])
def test_box_four_overwrites_the_single_bed_slot_and_recalls_the_new_target(instant: int) -> None:
    snapshot = wire_store.load(family="jensen")
    scenario = snapshot["scenarios"]["jensen:hardware_memory"]
    timeline = wire_contract.timeline(scenario, snapshot["chars"], instant)
    reports = {
        timeline.operations[trigger - 1].command: frame
        for _, trigger, kind, _, frame, *_ in timeline.device
        if kind == "notify"
    }
    assert reports["connect"] == "0a00400004"
    for name in ("massage_toggle", "massage_head_toggle", "massage_foot_toggle"):
        row = scenario["commands"][name]
        assert row["status"] == "unsupported" and row["intended"]
        assert not any(op.command == name for op in timeline.operations)
    assert "memory_recall_2" not in scenario["commands"]
    assert [
        op.payload.hex()
        for op in timeline.operations
        if op.command.startswith("memory") and op.payload.hex() != _QUERY
    ] == ["108000000000", "104000000000", "108000000000", "104000000000", "108000000000"]
    assert reports["memory:recall_saved_1"] == "10fff875cc74"
    assert reports["memory:recall_replaced"] == "10ffc276cc74"
    assert reports["memory:recall_replaced"] == reports["motion:prepare_interrupted_flat"]


@pytest.mark.parametrize("instant", [0, 1])
def test_linon_write_only_route_and_both_lease_endings(instant: int) -> None:
    snapshot = wire_store.load(family="jensen")
    scenario = snapshot["scenarios"]["svane:jensen_linon"]
    info = scenario["info"]
    delta = info["second"] if instant else {}
    commands = dict(wire_contract.ordered(scenario["commands"], delta.get("commands", {})))
    timeline = wire_contract.timeline(scenario, snapshot["chars"], instant)
    scoped = delta.get("gatt_services", info["gatt_services"])
    (lamp_service,) = (
        service for service, chars in info["setup"]["gatt"]["services"] if _uuid("a8e0") in chars
    )
    assert lamp_service == _uuid("d07b")
    wire_store.require_full(scenario)

    def writes(name: str) -> list[tuple[int, str, str, str]]:
        return [
            (
                op.at_ms - commands[name]["at_ms"],
                (lamp_service if op.characteristic == _uuid("a8e0") else scoped[str(index)])[4:8],
                op.characteristic[4:8],
                op.payload.hex(),
            )
            for index, op in enumerate(timeline.operations, 1)
            if op.command == name
        ]

    assert info["receiver"] == "model"
    assert info["time_controls"] == [] and not delta.get("gaps", info.get("gaps"))
    assert not timeline.device and all(op.kind is True for op in timeline.operations)
    assert commands["read_positions"]["status"] == "no_writes"
    assert writes("preset_flat") == [(0, "abcb", "143d", "00"), (7, "c258", "143d", "00")]
    assert writes("lights_on") == [(0, "d07b", "a8e0", "010000")]
    assert writes("lights_off") == [(0, "d07b", "a8e0", "000000")]
    assert [(at, key, value) for at, _, _, key, value in timeline.published] == [
        (commands[name]["at_ms"] + 7, "under_bed_lights_on", on)
        for name, on in (("lights_toggle", True), ("lights_on", True), ("lights_off", False))
    ]
    # Adjustable Sleep 2.0.37 TV105–108, TV112–115 and TV099–100.
    for name, head, foot in (
        ("move_back_legs_up", "01ac", "01ac"),
        ("motion:head_up_foot_down", "01ac", "bae9"),
        ("motion:head_down_foot_up", "bae9", "01ac"),
        ("motion:both_down", "bae9", "bae9"),
    ):
        assert writes(name) == [
            (0, "abcb", head, "01"),
            (807, "c258", foot, "01"),
            (1614, "abcb", "01ac", "ff"),
            (1621, "c258", "01ac", "ff"),
        ]

    for end, end_ms, refreshes, stops in (("expire", 2000, 3, 1), ("stop", 1300, 2, 2)):
        name = f"lease:{end}"
        row = commands[name]
        assert row["ended_ms"] == end_ms and row["call"]["mode"] == "stream"
        assert row["call"]["renew_after_ms"] == 800
        assert row["before_release"] == refreshes
        assert writes(name) == (
            [(807 * i, "abcb", "bae9", "01") for i in range(refreshes)]
            + [
                (end_ms + 7 * i, axis, "01ac", "ff")
                for i, axis in enumerate(("abcb", "c258") * stops)
            ]
        )


async def test_replay_rejects_an_older_position_for_a_saved_favourite() -> None:
    snapshot = wire_store.load(family="jensen")
    sid = "jensen"
    assert await wire_snapshot.replay(snapshot, [sid], require_full=True) == {}
    scenario = snapshot["scenarios"][sid]
    stream = wire_contract.timeline(scenario, snapshot["chars"], 0)
    (save,) = (
        event
        for event in scenario["info"]["device"]
        if event[2] == "notify" and stream.operations[event[1] - 1].command == "memory_program_1"
    )
    assert save[4] == "10ff30753075"
    save[4] = "10ff5c766874"  # Valid startup position but not the pose saved here.
    failures = await wire_snapshot.replay(snapshot, [sid], require_full=True)
    assert "memory:recall_saved_1" in failures[sid]


async def test_replay_rejects_a_linon_release_on_the_other_motor() -> None:
    snapshot = wire_store.load(family="jensen")
    sid = "svane:jensen_linon"
    assert await wire_snapshot.replay(snapshot, [sid], require_full=True) == {}
    scenario = snapshot["scenarios"][sid]
    stream = wire_contract.timeline(scenario, snapshot["chars"], 0)
    first, second, *_ = (
        str(n)
        for n, op in enumerate(stream.operations, 1)
        if op.command == "lease:stop" and op.payload == b"\xff"
    )
    services = scenario["info"]["gatt_services"]
    assert (services[first], services[second]) == (_uuid("abcb"), _uuid("c258"))
    services[first] = services[second]
    failures = await wire_snapshot.replay(snapshot, [sid], require_full=True)
    assert "gatt_services" in failures[sid]


async def test_jmc_report_selects_capabilities(monkeypatch: pytest.MonkeyPatch) -> None:
    # The 2.0.29 parser vector [10, 0, 67, 0, 5] decodes to mask 0x67:
    # both massage motors and light, with bit 0x10 for fan clear.
    monkeypatch.setattr(jensen, "_CONFIG", bytes.fromhex("0a00430005"))
    scenario, layout = case("jensen:props_wwr")
    result = await wire_snapshot.capture_scenario(scenario, layout)
    commands = result["commands"]
    assert "fan_level_10" not in commands
    assert commands["light_level_10"]["status"] == "ok"
    assert commands["massage_foot_toggle"]["status"] == "ok"
    assert not result.get("gaps")
