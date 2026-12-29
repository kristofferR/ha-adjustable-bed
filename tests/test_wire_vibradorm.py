"""Lattoflex, legacy Vibradorm, Caresse, Werkmeister and VMAT wire contracts."""

from __future__ import annotations

import json
from itertools import pairwise
from pathlib import Path

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.vibradorm import Lattoflex, Legacy, Remote, build
from tests.vibradorm_vectors import CBI, FROZEN, LIGHT, MOTOR

_LATTOFLEX = "lattoflex"
_GENERIC = ("vibradorm", "vibradorm:props_write", "vibradorm:props_wwr")
_BASIC = "vibradorm_app"
_RESTORED = "vibradorm_app:caresse_restored"
_WERK = "vibradorm_app:werkmeister_7"
_VMAT = ("00", "01", "07", "11", "12", "13")
_MOTOR = "00001526-9f03-0de5-96c5-b8f4f3081186"
_LIGHT = "00001529-9f03-0de5-96c5-b8f4f3081186"
_CBI = "00001550-9f03-0de5-96c5-b8f4f3081186"
_RX = "00001551-9f03-0de5-96c5-b8f4f3081186"
_VECTORS = json.loads((Path(__file__).parent / "fixtures/lattoflex/vectors.json").read_bytes())
_LAT = {v["id"]: v["expected_bytes"].replace(" ", "") for v in _VECTORS["test_vectors"]}


@pytest.fixture
def snapshot() -> wire_store.Snapshot:
    return wire_store.load(family="vibradorm")


def _traffic(
    trace: wire_contract.Timeline, command: str
) -> list[tuple[int, str, str | bool | None, str]]:
    ops = [op for op in trace.operations if op.command == command]
    return [(op.at_ms - ops[0].at_ms, op.characteristic, op.kind, op.payload.hex()) for op in ops]


def _packets(trace: wire_contract.Timeline, command: str) -> list[str]:
    return [op.payload.hex() for op in trace.operations if op.command == command and op.payload]


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("remote", _VMAT)
def test_vmat_delivers_held_commands_and_releases(snapshot, instant, remote) -> None:
    case = snapshot["scenarios"][f"vibradorm_app:vmat_{remote}"]
    wire_store.require_full(case, snapshot)
    trace = wire_contract.timeline(case, snapshot["chars"], instant)
    basic = remote in ("00", "01", "12")
    endpoint, stop = (_MOTOR, "ff") if basic else (_CBI, "00ff")
    allowed = {"0b"} if basic else {"000b", "800b"}
    assert _traffic(trace, "connect") == [(0, _RX, "notify", "")]
    for phase, stop_count in (("expire", 1), ("stop", 2)):
        frames = _traffic(trace, f"lease:{phase}")
        held, released = frames[:-stop_count], frames[-stop_count:]
        assert len(held) > 1 and {frame[3] for frame in held} <= allowed
        assert len({frame[3] for frame in held}) == 1
        assert all((uuid, response) == (endpoint, basic) for _, uuid, response, _ in frames)
        assert all(later[0] - earlier[0] == 107 for earlier, later in pairwise(held))
        assert [frame[3] for frame in released] == [stop] * stop_count


@pytest.mark.parametrize("instant", [0, 1])
def test_vmat_floor_memory_and_reply_gated_sync(snapshot, instant) -> None:
    for remote, endpoint, response, phase in (("01", _LIGHT, True, ""), ("07", _CBI, False, "8011")):
        case = snapshot["scenarios"][f"vibradorm_app:vmat_{remote}"]
        trace = wire_contract.timeline(case, snapshot["chars"], instant)
        for minutes in (1, 60):
            packet = f"fa00{minutes:02x}" if response else f"{phase}fa{minutes:02x}"
            assert _traffic(trace, f"floor:{minutes}") == [(0, endpoint, response, packet)]

    case = snapshot["scenarios"]["vibradorm_app:vmat_07"]
    trace = wire_contract.timeline(case, snapshot["chars"], instant)
    for slot, code in enumerate(("0e", "0f", "0c", "1a", "1b", "1c"), 1):
        packets = _packets(trace, f"button:program_memory_{slot}")
        assert packets[:4] in [
            ["000d", "800d", "000d", "800d"], ["800d", "000d", "800d", "000d"],
        ]
        assert packets[4:] == ["00" + code, *(["00ff"] * 4)]
    assert not _traffic(trace, "save:refused")
    for command, action, reply in (
        ("hold_sync", "18", "3f0000"), ("button:vibradorm_app_sync", "19", "203f40"),
    ):
        traffic = _traffic(trace, command)
        assert traffic[0][3] in ("003d3f", "803d3f")
        assert traffic[1][0] == 107
        assert {frame[3][2:] for frame in traffic[1:-1]} == {action}
        assert traffic[-1][3] == "00ff"
        trigger = next(i for i, op in enumerate(trace.operations, 1) if op.command == command)
        at = trace.operations[trigger - 1].at_ms + 7
        ordinal = trace.device.index([at, trigger, "notify", _RX, reply, 0]) + 1
        assert [
            at, ordinal, "state", "vibradorm_app_sync_observed", "on" if action == "19" else "off"
        ] in trace.published


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize(
    ("sid", "writer", "expiry", "stop", "release"),
    [
        (_LATTOFLEX, _CBI, "000b", "000b", None),
        *((sid, _MOTOR, "0b", "0b", "ff") for sid in _GENERIC),
        (_BASIC, _MOTOR, "0b", "0b", "ff"),
        (_RESTORED, _CBI, "000b", "800b", "00ff"),
        (_WERK, _CBI, "800b", "000b", "00ff"),
    ],
)
def test_refresh_and_release(
    snapshot: wire_store.Snapshot,
    sid: str,
    instant: int,
    writer: str,
    expiry: str,
    stop: str,
    release: str | None,
) -> None:
    case = snapshot["scenarios"][sid]
    wire_store.require_full(case)
    assert case["info"]["second"] == {"commands": {}, "instant": 1}
    assert not case["info"]["time_controls"] and not case["info"].get("interrupted_writes")
    trace = wire_contract.timeline(case, snapshot["chars"], instant)
    response = sid not in (_LATTOFLEX, "vibradorm:props_wwr")
    for op in trace.operations:
        if op.payload:
            assert op.kind is response
            assert op.characteristic in ({_MOTOR, _CBI, _LIGHT} if sid in _GENERIC else {writer})
    finite = sid in _GENERIC
    for key, held, end in (
        ("lease:expire", expiry, 650 if finite else 2000),
        ("lease:stop", stop, 350 if finite else 1375),
    ):
        row = case["commands"][key]
        if finite:
            assert row["call"]["mode"] == "finite_probe" and case["info"]["no_lease"]
        else:
            assert (row["call"]["duration_ms"], row["call"]["renew_after_ms"]) == (1200, 800)
        ticks = range(0, end, 107)
        assert (row["ended_ms"], row["before_release"]) == (end, len(ticks))
        frames = [(ms, writer, response, held) for ms in ticks]
        if release:
            frames.append((end, writer, response, release))
            if key == "lease:stop":
                frames.append((end + 7, writer, response, release))
        assert _traffic(trace, key) == frames


@pytest.mark.parametrize("instant", [0, 1])
def test_lattoflex_queries_targets_and_accessory_feedback(
    snapshot: wire_store.Snapshot, instant: int
) -> None:
    case = snapshot["scenarios"][_LATTOFLEX]
    trace = wire_contract.timeline(case, snapshot["chars"], instant)
    queries = [_LAT[f"V-{kind}-query"] for kind in ("bed", "engine", "lamp", "heating")]
    assert _traffic(trace, "connect") == [
        (0, _RX, "notify", ""),
        *((100 + i * 107, _CBI, False, query) for i, query in enumerate(queries)),
    ]
    assert trace.device[:4] == [
        [107, 2, "notify", _RX, "3d1f06310000000000", 0],
        [214, 3, "notify", _RX, "3f017dfa7dc8fa00", 0],
        [321, 4, "notify", _RX, "1101033c", 0],
        [428, 5, "notify", _RX, "35000001", 0],
    ]
    # Bleak owns V-cccd. Every other V vector is an application write.
    assert case["info"]["setup"]["gatt"]["descriptors"][_RX] == [
        "00002902-0000-1000-8000-00805f9b34fb"
    ]
    assert {v for k, v in _LAT.items() if k != "V-cccd"} <= {
        op.payload.hex() for op in trace.operations if op.characteristic == _CBI
    }
    for name, axis in (
        ("head", "head"),
        ("back", "back"),
        ("legs", "leg"),
        ("feet", "foot"),
        ("bed_height", "bed"),
    ):
        for direction in ("up", "down"):
            assert _packets(trace, f"{name}_{direction}") == [_LAT[f"V-{axis}-{direction}"]]
        assert not _traffic(trace, f"{name}_stop")
    assert not _traffic(trace, "stop_all")
    # A press lasts a second, and the target repeats all that time.
    assert _packets(trace, "button:lattoflex_reset_position") == [
        "003d3f", *[_LAT["V-reset"]] * 10, "003d3f",
    ]
    assert _packets(trace, "preset_flat") == ["003d3f", *[_LAT["V-zero"]] * 8]
    for i in range(1, 16):
        target = _LAT[f"V-PF{i:02}"]
        assert _packets(trace, f"button:lattoflex_finder_{i}") == ["003d3f", *[target] * 8]
    for i in range(1, 4):
        assert _packets(trace, f"memory_recall_{i}") == ["003d3f", *[_LAT[f"V-LM{i:02}"]] * 7]
    assert _packets(trace, "drawing:apply") == ["003d3f", *[_LAT["V-draw"]] * 8]
    assert _packets(trace, "drawing:undo") == [*[_LAT["V-undo"]] * 10, "003d3f"]
    assert set(_packets(trace, "hold:flat")[1:]) == {_LAT["V-zero"]}
    assert len(_packets(trace, "hold:flat")) == 25
    assert _packets(trace, "button:lattoflex_lamp_memory") == [_LAT["V-lamp-set"], "003d11"]
    assert _packets(trace, "button:lattoflex_heating_memory") == [_LAT["V-heating-set"], "003d35"]
    assert _packets(trace, "lamp:stock") == [_LAT["V-lamp-off"], "003d11"]
    assert _packets(trace, "heat:stock_off") == [_LAT["V-heating-off"], "003d35"]
    assert _packets(trace, "light_timer_2 min") == ["00110602", "003d11"]
    assert _packets(trace, "switch:lattoflex_heating=off") == ["0035003c", "003d35"]
    assert [event[1] for event in trace.device] == [
        n for n, op in enumerate(trace.operations, 1) if op.payload.hex() in queries
    ]
    for ordinal, (ms, trigger, kind, uuid, payload, subscription) in enumerate(trace.device, 1):
        op = trace.operations[trigger - 1]
        assert (ms, kind, uuid, subscription) == (op.at_ms + 7, "notify", _RX, 0)
        assert op.payload.hex() == "003d" + payload[:2]
        published = {
            field: value for t, n, _, field, value in trace.published if (t, n) == (ms, ordinal)
        }
        if op.command == "drawing:apply":
            assert payload == "3f0119324b647d00"
            # Sampled when the press ends, a second later.
            assert [ordinal, "diagnostic", "engine", {"axes": [25, 50, 75, 100, 125]}] in [
                sample[1:] for sample in trace.published
            ]
        if op.command == "light_timer_2 min":
            assert payload == "11010602"
            assert (published["light_level"], published["light_timer_option"]) == (6, "2 min")
        if op.command == "switch:lattoflex_heating=off":
            assert payload == "3500003c"
            assert published["lattoflex_heating_on"] is False
            assert published["lattoflex_heating_timer"] == "60 min"


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("sid", _GENERIC)
def test_legacy_store_and_status_use_separate_channels(
    snapshot: wire_store.Snapshot, sid: str, instant: int
) -> None:
    trace = wire_contract.timeline(snapshot["scenarios"][sid], snapshot["chars"], instant)
    response = sid != "vibradorm:props_wwr"
    for op in trace.operations:
        if op.payload:
            role = {_MOTOR: MOTOR, _LIGHT: LIGHT, _CBI: CBI}[op.characteristic]
            assert op.payload.hex() in FROZEN["legacy"][role]
    assert _traffic(trace, "connect") == [(0, _RX, "notify", ""), (0, _CBI, response, "003d3f")]
    for axis, up, down in (
        ("head", "0b", "0a"),
        ("back", "0b", "0a"),
        ("legs", "09", "08"),
        ("feet", "09", "08"),
    ):
        assert _packets(trace, f"{axis}_up") == [up] * 10 + ["ff"]
        assert _packets(trace, f"{axis}_down") == [down] * 10 + ["ff"]
    for slot, word in enumerate(("0e", "0f", "0c", "1a", "1b", "1c"), 1):
        assert _packets(trace, f"memory_recall_{slot}") == [word] * 200 + ["ff"]
    assert _traffic(trace, "memory:save") == [
        *(
            (7 * i, _CBI, response, word)
            for i, word in enumerate(("800d", "000d", "800d", "000d", "800e"))
        ),
        *((ms, _MOTOR, response, "ff") for ms in (35, 42, 49, 56)),
    ]
    assert _packets(trace, "memory:restore") == ["0e"] * 200 + ["ff"]
    assert _packets(trace, "lights_on") == ["ff0000"]
    assert _packets(trace, "lights_off") == ["000000"]
    assert _packets(trace, "massage_toggle") == ["003401"]
    assert _packets(trace, "vibration:off") == ["003400"]
    expected = (
        ("connect", "003d3f", "203f000dac1b58", 34.0, 22.5),
        ("read_non_notifying_positions", "003d3f", "203f0008340af0", 20.4, 9.0),
        ("read_positions", "803d3f", "203f0008340af0", 20.4, 9.0),
        ("position:raised", "003d3f", "203f000b360af0", 27.9, 9.0),
        ("position:lowered", "003d3f", "203f00087a0af0", 21.1, 9.0),
        ("position:restored", "803d3f", "203f000b360af0", 27.9, 9.0),
    )
    for n, (event, (key, query, reply, back, legs)) in enumerate(
        zip(trace.device, expected, strict=True), 1
    ):
        op = trace.operations[event[1] - 1]
        assert (op.command, op.characteristic, op.payload.hex()) == (key, _CBI, query)
        assert event == [op.at_ms + 7, event[1], "notify", _RX, reply, 0]
        assert [event[0], n, "position", "back", back] in trace.published
        assert [event[0], n, "position", "legs", legs] in trace.published


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("sid", [_BASIC, _RESTORED, _WERK])
def test_app_info_reads_then_three_reply_gated_articles_only_on_cbi(
    snapshot: wire_store.Snapshot, sid: str, instant: int
) -> None:
    trace = wire_contract.timeline(snapshot["scenarios"][sid], snapshot["chars"], instant)
    key = "button:vibradorm_app_refresh_info"
    basic = sid == _BASIC
    assert _traffic(trace, "connect") == ([] if basic else [(0, _RX, "notify", "")])
    reads = ("2a00", "2a29", "2a24", "2a26", "2a28")
    assert _traffic(trace, key) == [
        *((0, f"0000{suffix}-0000-1000-8000-00805f9b34fb", "read", "") for suffix in reads),
        *((ms, _CBI, True, "01a0c8") for ms in (() if basic else (0, 7, 14))),
    ]
    events = [
        (n, event)
        for n, event in enumerate(trace.device, 1)
        if isinstance(event[1], int) and trace.operations[event[1] - 1].command == key
    ]
    assert len(events) == (5 if basic else 8)
    for i, (ordinal, event) in enumerate(events):
        op = trace.operations[event[1] - 1]
        if i < 5:
            assert event[:4] == [op.at_ms, event[1], "value", op.characteristic]
            if i < 2:
                continue
            field, decoded = (("model", "Model B"), ("firmware", "1.2"), ("software", "2.1"))[i - 2]
        else:
            assert event == [op.at_ms + 7, event[1], "notify", _RX, "21a0c820410020", 0]
            field, decoded = "main_firmware_article", " A\x00 "
        assert [event[0], ordinal, "state", "vibradorm_app_" + field, decoded] in trace.published
    if basic:
        assert not any(e[2] == "notify" for e in trace.device)


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("sid", [_BASIC, _RESTORED, _WERK])
def test_app_section_and_slot_commands(
    snapshot: wire_store.Snapshot, sid: str, instant: int
) -> None:
    trace = wire_contract.timeline(snapshot["scenarios"][sid], snapshot["chars"], instant)
    if sid == _BASIC:
        assert _packets(trace, "back_up") == ["0b"] * 10 + ["ff"]
        assert _packets(trace, "legs_down") == ["08"] * 10 + ["ff"]
        assert _packets(trace, "hold_all_up") == ["10"] * 10 + ["ff"]
        assert _packets(trace, "hold_all_down") == ["00"] * 10 + ["ff"]
    else:
        for axis, up, down in (
            ("head", "0003", "8002"),
            ("back", "000b", "800a"),
            ("legs", "0009", "8008"),
            ("feet", "0005", "8004"),
        ):
            if axis == "feet" and sid == _RESTORED:
                assert not _traffic(trace, "feet_up") and not _traffic(trace, "feet_down")
                continue
            assert _packets(trace, f"{axis}_up") == [up] * 10 + ["00ff"]
            assert _packets(trace, f"{axis}_down") == [down] * 10 + ["00ff"]
        assert _packets(trace, "hold_all_up") == ["8010"] * 10 + ["00ff"]
        assert _packets(trace, "hold_all_down") == ["0000"] * 10 + ["00ff"]
        for slot, word in enumerate(("000e", "000f", "000c", "001a", "001b", "001c"), 1):
            assert _packets(trace, f"memory_recall_{slot}") == [word] * 10 + ["00ff"]
            assert (
                _packets(trace, f"memory_program_{slot}")
                == ["800d", "000d"] * 2 + [word] + ["00ff"] * 4
            )
            if sid == _WERK:
                assert (
                    _packets(trace, f"save:{slot}") == ["000d", "800d"] * 2 + [word] + ["00ff"] * 4
                )
                assert _packets(trace, f"recall:{slot}") == ["80" + word[-2:], "00ff"]


@pytest.mark.parametrize("instant", [0, 1])
def test_caresse_controls_match_the_layout_and_active_massage_mode(
    snapshot: wire_store.Snapshot, instant: int
) -> None:
    cases = snapshot["scenarios"]
    restored = cases[_RESTORED]
    commands = restored["commands"]
    trace = wire_contract.timeline(restored, snapshot["chars"], instant)
    for key in (
        "head_up",
        "head_down",
        "memory_recall_1",
        "memory_program_1",
        "lights_on",
        "lights_off",
        "lights_toggle",
    ):
        row = cases[_BASIC]["commands"][key]
        assert row["error"] == "ValueError" and row["intended"] and not row["writes"]
        assert commands[key]["status"] == "ok" and _traffic(trace, key)
    for key in ("feet_up", "feet_down"):
        for sid in (_BASIC, _RESTORED):
            row = cases[sid]["commands"][key]
            assert row["intended"] and not row["writes"]
        assert cases[_WERK]["commands"][key]["status"] == "ok"
    assert _packets(trace, "lights_toggle") == ["90110600"]
    assert _packets(trace, "lights_on") == ["10110600"]
    assert _packets(trace, "lights_off") == ["90110000"]
    assert not _traffic(trace, "floor:timer")
    assert _packets(trace, "floor:apply") == ["90110601"]
    assert _packets(trace, "select:vibradorm_app_mood_palette=#1ba1e2") == ["907701001aa1e2"]
    assert _packets(trace, "number:vibradorm_app_mood_speed=0") == ["10770912"]
    assert _packets(trace, "number:vibradorm_app_mood_speed=8") == ["90770902"]

    # MR038, MR039, MR040. Switching modes first shuts down the previous one.
    auto = "button:vibradorm_app_massage_automatic"
    individual = "button:vibradorm_app_massage_individual"
    assert _packets(trace, auto) == ["10300101030300000000"]
    assert _packets(trace, individual) == ["903400", "10300001000000000000"]
    assert _packets(trace, "automatic:activate") == ["903400", "10300101030300000000"]
    for zone, packets in (
        ("head", ("90300005030000000000", "10300005040000000000", "90300005030000000000")),
        ("foot", ("10300005030300000000", "90300005030400000000", "10300005030300000000")),
    ):
        for action, packet in zip(("toggle", "up", "down"), packets, strict=True):
            key = f"massage_{zone}_{action}"
            for sid in (_BASIC, _RESTORED, _WERK):
                row = cases[sid]["commands"][key]
                assert row["intended"] and not row["writes"]
            assert commands[key]["step"] < commands[auto]["step"]
            assert _packets(trace, f"individual:{zone}:{action}") == [packet]
    for wave, packet in enumerate(
        (
            "90300101030300000000",
            "10300201030300000000",
            "90300301030300000000",
            "10300401030300000000",
        ),
        1,
    ):
        row = commands[f"select:vibradorm_app_massage_wave={wave}"]
        assert row["intended"] and not row["writes"]
        assert commands[individual]["step"] < row["step"] < commands["automatic:activate"]["step"]
        assert _packets(trace, f"automatic:wave:{wave}") == [packet]
    assert [
        (state["automatic"], state["individual"], state["effect"])
        for _, _, kind, key, state in trace.published
        if kind == "diagnostic" and key == "massage_intent"
    ] == [(8, 10, 0), (8, 9, 0), (7, 10, 4)]
    assert [
        value for _, _, _, key, value in trace.published if key == "vibradorm_app_massage_wave"
    ][-4:] == ["1", "2", "3", "4"]


@pytest.mark.parametrize("instant", [0, 1])
def test_werkmeister_floor_sync_and_link_loss(snapshot: wire_store.Snapshot, instant: int) -> None:
    case = snapshot["scenarios"][_WERK]
    commands = case["commands"]
    trace = wire_contract.timeline(case, snapshot["chars"], instant)
    for minutes in (0, 1, 60):
        assert not _traffic(trace, f"floor:{minutes}:timer")
        for level, raw in enumerate(("20", "40", "60", "80", "a0", "c0", "e0", "fa"), 1):
            assert _packets(trace, f"floor:{minutes}:{level}") == [f"0011{raw}{minutes:02x}"]
        assert _packets(trace, f"floor:{minutes}:off") == [f"001100{minutes:02x}"]
    for key, query, reply, held, end, channel in (
        ("hold_sync", "803d3f", "3f0000", "0018", 1000, 0),
        ("button:vibradorm_app_sync", "803d3f", "203f40", "0019", 1000, 0),
        ("sync:again", "003d3f", "3f0000", "8018", 350, 0),
        # The alternating bit goes on over the reconnect.
        ("sync:reconnect", "803d3f", "203f40", "0019", 350, 1),
    ):
        assert _traffic(trace, key) == [
            (0, _CBI, True, query),
            *((ms, _CBI, True, held) for ms in range(7, end, 107)),
            (end, _CBI, True, "00ff"),
        ]
        trigger = next(i for i, op in enumerate(trace.operations, 1) if op.command == key)
        at = commands[key]["at_ms"] + 7
        ordinal = trace.device.index([at, trigger, "notify", _RX, reply, channel]) + 1
        assert [
            at,
            ordinal,
            "state",
            "vibradorm_app_sync_observed",
            "on" if reply == "203f40" else "off",
        ] in trace.published
    fault = commands["fault:link_loss"]
    assert (fault["error"], fault["detail"], fault["elapsed_ms"]) == (
        "ConnectionError",
        "Not connected",
        214,
    )
    assert fault["intended"] and _traffic(trace, "fault:link_loss") == [
        (0, _CBI, True, "0005"),
        (107, _CBI, True, "0005"),
    ]
    assert [
        fault["at_ms"] + 135,
        "before:fault:link_loss",
        "disconnect",
        "-",
        "",
        "link_loss",
    ] in trace.device
    assert commands["reconnect:fault:link_loss"]["handles"][:2] == [[258, _CBI], [259, _RX]]
    assert _traffic(trace, "reconnect:fault:link_loss") == [(0, _RX, "notify", "")]
    assert _traffic(trace, "feet:retry") == [(0, _CBI, True, "8005"), (100, _CBI, True, "00ff")]


@pytest.mark.parametrize(
    ("sid", "error", "detail"),
    [
        (_WERK, "ValueError", f"Missing exact {_RX} characteristic"),
        (
            _LATTOFLEX,
            "BedNotConnectedError",
            "The selected receiver does not expose the Lattoflex command and notification channels.",
        ),
    ],
)
async def test_no_notification_channel_refuses_setup_before_io(
    sid: str, error: str, detail: str
) -> None:
    scenario, layout = wire_inputs.case(sid)
    route = Route(scenario.bed_type, None, sid, layout, scenario.entry_data)
    recipe = build(route)
    assert recipe
    layout["services"]["00001525-9f03-0de5-96c5-b8f4f3081186"].remove(_RX)
    assert build(route) is None
    clock = wire_snapshot.FakeClock()
    recorder = wire_snapshot.Recorder(clock)
    client = wire_snapshot.ModelClient(recorder, layout, recipe)
    with wire_snapshot.virtual_time(clock):
        controller = await wire_snapshot._build(scenario, client)
        result = await wire_snapshot._connect(controller, recorder, clock)
    assert (result["error"], result["detail"]) == (error, detail)
    assert not recorder.operations and not recorder.device


def test_receiver_rejects_wrong_route_toggle_refresh_and_sync_branch() -> None:
    replies: list[tuple[str, bytes]] = []

    def notify(uuid: str, data: bytes) -> None:
        replies.append((uuid, data))

    for receiver, uuid, frame in (
        (Legacy(), _CBI, "803d3f"),
        (Legacy(), _MOTOR, "000b"),
        (Lattoflex(), _CBI, "00ff"),
        (Lattoflex(), _CBI, "000e013fff00000000"),
        (Remote("6"), _MOTOR, "0b"),
        (Remote("6"), _CBI, "003d3f"),
        (Remote("6"), _CBI, "01a0c8"),
        (Remote("7"), _CBI, "0018"),
        (Remote("7"), _CBI, "10300101030300000000"),
    ):
        receiver.respond("subscribe", _RX, b"", 0, notify)
        with pytest.raises(ValueError):
            receiver.respond("write", uuid, bytes.fromhex(frame), 7, notify)
    assert not replies
    caresse = Remote("6")
    caresse.respond("subscribe", _RX, b"", 0, notify)
    caresse.respond("write", _CBI, bytes.fromhex("10300101030300000000"), 7, notify)
    with pytest.raises(ValueError, match="off frame"):
        caresse.respond("write", _CBI, bytes.fromhex("90300001000000000000"), 114, notify)
    bed = Remote("7")
    bed.respond("subscribe", _RX, b"", 0, notify)
    bed.respond("write", _CBI, bytes.fromhex("003d3f"), 7, notify)
    assert replies == [(_RX, bytes.fromhex("3f0000"))]
    with pytest.raises(ValueError, match="sync action"):
        bed.respond("write", _CBI, bytes.fromhex("8019"), 14, notify)
    bed.respond("write", _CBI, bytes.fromhex("8018"), 14, notify)
    with pytest.raises(ValueError, match="changed held"):
        bed.respond("write", _CBI, bytes.fromhex("0018"), 121, notify)
    with pytest.raises(ValueError, match="missing release"):
        bed.respond("before", "-", b"", 220, notify)
    assert not bed.intended("fault:link_loss", "ConnectionError", "Not connected", declared=True)
    assert not bed.intended(
        "feet_up", "ValueError", "This bed model does not offer that control", declared=False
    )
    assert not Remote("6").intended(
        "massage_foot_down",
        "ValueError",
        "This massage control is not available in the current massage mode",
        declared=True,
    )


@pytest.mark.parametrize(
    ("sid", "key", "original", "substitute", "failure"),
    [
        (_WERK, "sync:reconnect", "203f40", "3f0000", "command sync:reconnect write 1"),
        (
            _LATTOFLEX,
            "drawing:apply",
            "3f0119324b647d00",
            "3f017dfa7dc8fa00",
            "command drawing:undo write 0",
        ),
        (
            _RESTORED,
            "button:vibradorm_app_refresh_info",
            "21a0c820410020",
            "21a0c820",
            "gaps: ['button:vibradorm_app_refresh_info']",
        ),
        ("vibradorm", "position:restored", "203f000b360af0", "203f00087a0af0", "published at 10:"),
    ],
)
async def test_replay_detects_a_stale_or_truncated_reply(
    snapshot: wire_store.Snapshot, sid: str, key: str, original: str, substitute: str, failure: str
) -> None:
    assert await wire_snapshot.replay(snapshot, [sid], require_full=True) == {}
    case = snapshot["scenarios"][sid]
    trace = wire_contract.timeline(case, snapshot["chars"], 0)
    event = next(
        e
        for e in case["info"]["device"]
        if e[4] == original and trace.operations[e[1] - 1].command == key
    )
    event[4] = substitute
    failures = await wire_snapshot.replay(snapshot, [sid], require_full=True)
    assert failures[sid].startswith(failure)
