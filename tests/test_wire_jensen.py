"""Independent Adjustable Sleep vectors and both captured lease endings."""

from typing import Literal

import pytest

from custom_components.adjustable_bed.beds.base import BedController
from scripts import wire_contract, wire_snapshot, wire_store
from scripts.wire_beds import jensen
from scripts.wire_beds.jensen import _JmcBed, _LinonBed
from scripts.wire_inputs import case
from tests.hold_lease_wire import intervals, leased_hold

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
def test_jmc_session_seek_memory_and_leases(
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
    assert all(op.characteristic == _uuid("1111") for op in timeline.operations)
    assert all(
        op.kind in ("notify", "unnotify") or op.kind is response for op in timeline.operations
    )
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
    positions = {
        (key, value) for _, _, kind, key, value in timeline.published if kind == "position"
    }
    assert {("back", 50.0), ("legs", 0.0)} <= positions

    rejected = commands["memory_recall_1"]
    assert rejected["status"] == "error" and rejected["intended"]
    assert rejected["detail"] == "Jensen memory slot 1 has not been saved yet"
    assert writes("memory_program_1") == [(0, _QUERY)]
    assert reports("memory_program_1") == reports("memory:read_recalled_1") == ["10ff30753075"]
    assert writes("memory:recall_saved_1")[:4] == [
        (0, "120000000000"),
        (807, "140000000050"),
        (1614, "130200000032"),
        (2421, "100430753075"),
    ]
    assert reports("motion:read_at_rest") == reports("motion:read_after_leases")
    assert [frame for _, frame in writes("motion:interrupt_flat")] == ["108100000000"] * 3 + [
        _STOP
    ] * 2
    assert reports("motion:interrupt_flat")[-1] == "10009d763075"

    for end, end_ms, release in (
        ("expire", 2000, [(2149, _STOP)]),
        ("stop", 1375, [(1375, _STOP), (1382, _STOP)]),
    ):
        name = f"lease:{end}"
        row = commands[name]
        assert row["ended_ms"] == end_ms and row["call"]["mode"] == "stream"
        assert row["call"]["renew_after_ms"] == 800
        split = row["before_release"]
        assert split > 4
        assert writes(name)[:split] == [(307 * i, "100200000000") for i in range(split)]
        assert writes(name)[split:] == release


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
    for name, release in (("lease:expire", [2149]), ("lease:stop", [1375, 1382])):
        start = case["commands"][name]["at_ms"]
        assert [
            op.at_ms - start
            for op in stream.operations
            if op.command == name and op.payload.hex() == _STOP
        ] == release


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
    assert all(
        scenario["commands"][name].get("intended")
        for name in (
            "massage_toggle",
            "massage_head_toggle",
            "massage_foot_toggle",
        )
    )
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

    def writes(name: str) -> list[tuple[int, str, str, str]]:
        return [
            (
                op.at_ms - commands[name]["at_ms"],
                scoped.get(str(index), _uuid("d07b"))[4:8],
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
    combined = writes("move_back_legs_up")
    assert combined[:2] == [(0, "abcb", "01ac", "01"), (807, "c258", "01ac", "01")]
    assert [event[1:] for event in combined[-2:]] == [
        ("abcb", "01ac", "ff"),
        ("c258", "01ac", "ff"),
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


@pytest.mark.parametrize(("end", "stops"), [("expire", 1), ("stop", 2)])
async def test_standalone_jmc_lease_uses_the_scenario_layout(
    end: Literal["expire", "stop"],
    stops: int,
) -> None:
    async def move(controller: BedController) -> None:
        await controller.move_head_up()

    wire = await leased_hold("jensen", move, end_after_s=2, end=end)
    assert len(wire.held) > wire.pulse_count
    assert intervals(wire.held) == {307}
    assert {write.data.hex() for write in wire.held} == {"100100000000"}
    assert [write.data.hex() for write in wire.after] == [_STOP] * stops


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
