"""MFRM Sleepy's Elite canonical v2 and the separate historical receiver captures."""

from __future__ import annotations

import asyncio
import csv
from collections import defaultdict
from dataclasses import replace
from pathlib import Path

import pytest

from scripts import wire_contract, wire_inputs, wire_store
from scripts import wire_snapshot as wire
from scripts.wire_beds import Route
from scripts.wire_beds.sleepys import Sleepys, build

_APP = "sleepys_elite_app"
_STAR = f"{_APP}:box25_star"
_NUS = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_VENDOR = "00002a29-0000-1000-8000-00805f9b34fb"
_REVISION = "00002a28-0000-1000-8000-00805f9b34fb"
_FFE9 = "0000ffe9-0000-1000-8000-00805f9b34fb"
_1525 = "62741525-52f9-8864-b1ab-3b3a8d65950b"
_WAKE = "5a0b00a5"
_STAR_STOP = "5a010310300fa5"
_N_STOP = "05020000000000"
_LEASES = {
    "sleepys_box15": (_FFE9, "e6fe16010000000004", "e6fe16000000000005"),
    "sleepys_box24": (_1525, "05020000000100", _N_STOP),
    "sleepys_box25": (_TX, "05020000000200", _N_STOP),
    "sleepys_box25:box25_legacy": (_TX, "05020000000200", _N_STOP),
    "sleepys_box25:box25_star": (_TX, "5a0103103001a5", _STAR_STOP),
    _APP: (_TX, "05020000000100", _N_STOP),
    _STAR: (_TX, "5a0103103000a5", _STAR_STOP),
}


def _uuid(value: str) -> str:
    value = value.lower()
    return f"0000{value}-0000-1000-8000-00805f9b34fb" if len(value) == 4 else value


def _routes(selector: str) -> dict[str, dict[str, str]]:
    with (Path(__file__).parent / "fixtures/sleepys_elite_routes_v2.tsv").open() as table:
        return {
            row["builder"]: row
            for row in csv.DictReader(table, delimiter="\t")
            if row["selector"] == selector
        }


@pytest.mark.parametrize(
    "selector",
    [
        "none",
        "BOX15",
        "BOX24",
        "BOX1220",
        "BOX1221",
        "BOX2422",
        "BOX2442",
        "BOX3633",
        "BOX25",
        "BOX25_STAR",
    ],
)
async def test_explicit_selector_owns_setup_motor_and_release(selector: str) -> None:
    rows = _routes(selector)
    wake = rows["keepConnect"]
    service, tx = _uuid(wake["write_service"]), _uuid(wake["write_characteristic"])
    notify_service, rx = map(_uuid, wake["notify_target"].split("/"))
    services = {service: [tx]}
    services.setdefault(notify_service, []).append(rx)
    scenario = wire_inputs.Scenario(
        "unrelated-label", _APP, entry_data={"sleepys_elite_selector": selector}
    )
    layout = {"services": services}
    clock = wire.FakeClock()
    with wire.virtual_time(clock):
        recorder = wire.Recorder(clock)
        scenario, client = wire.capture_client(scenario, recorder, layout, family="sleepys")
        assert isinstance(client, wire.ModelClient)
        controller = await wire._build(scenario, client)
        assert (await wire._connect(controller, recorder, clock))["status"] == "ok"
        await controller.move_head_up()
        await controller.stop_all()
        if selector in {"BOX25", "BOX25_STAR"}:
            await controller.set_motor_position("lumbar", 55)
            sequence = ("changePosition",)
            if selector == "BOX25_STAR":
                sequence = ("voiceStop", "changePosition")
        else:
            # The exact BOX15 reduction is an empty GATT value.
            await controller.set_massage_intensity("all", 2)
            sequence = ("massageOff", "massageMode1", "meanwhileStrengthReduce", "stop")
        client.check_model()
    assert [(uuid, kind, data) for _, uuid, kind, data in recorder.events] == [
        (tx, True, bytes.fromhex(_WAKE)),
        (rx, "notify", b""),
    ] + [
        (tx, selector == "BOX3633", bytes.fromhex(rows[key]["wire_hex"]))
        for key in ("headUp", "stop", *sequence)
    ]
    assert recorder.device and all(event[3] == rx for event in recorder.device)
    assert rows["setAlarm"]["disposition"] == rows["queryAlarm"]["disposition"] == "EXCLUDED"


@pytest.mark.parametrize("failures", [1, 2])
async def test_app_retries_the_same_probe_once_before_notify(
    monkeypatch: pytest.MonkeyPatch, failures: int
) -> None:
    scenario, layout = wire_inputs.case(_STAR)
    clock = wire.FakeClock()
    with wire.virtual_time(clock):
        recorder = wire.Recorder(clock)
        scenario, client = wire.capture_client(scenario, recorder, layout, family="sleepys")
        controller = await wire._build(scenario, client)
        write = client.write_gatt_char
        attempts = []

        async def fail_probe(char, data, response=None):
            attempts.append((char.uuid, response, data.hex(), bool(client.active)))
            if len(attempts) <= failures:
                raise OSError("synthetic probe failure")
            await write(char, data, response=response)

        monkeypatch.setattr(client, "write_gatt_char", fail_probe)
        outcome = await wire._connect(controller, recorder, clock)
    assert attempts == [(_TX, True, _WAKE, False)] * 2
    if failures == 1:
        assert outcome["status"] == "ok" and client.active == {_RX: 0}
    else:
        assert outcome["error"] == "OSError" and not client.active


def test_app_selection_and_frame_boundaries() -> None:
    _, layout = wire_inputs.case(_APP)
    route = Route(_APP, None, "sleepys_box24", layout, {})
    assert build(route) is None
    assert build(replace(route, entry_data={"sleepys_elite_selector": "BOX15"})) is None
    assert build(replace(route, bed_type="sleepys_box24")) is None
    route = replace(route, entry_data={"sleepys_elite_selector": "BOX25_STAR"})
    assert build(replace(route, layout={**layout, "properties": {_TX: ["write"]}})) is None
    assert build(replace(route, layout={"services": {_NUS: [_RX], "other": [_TX]}})) is None
    recipe = build(route)
    assert recipe and isinstance(recipe.bed, Sleepys)
    bed = recipe.bed
    replies: list[bytes] = []

    def notify(uuid: str, data: bytes) -> None:
        assert uuid == _RX
        replies.append(data)

    def send(frame: str) -> None:
        bed.respond("write", _TX, bytes.fromhex(frame), 0, notify)

    with pytest.raises(ValueError):
        send("5ab000a5")
    send(_WAKE)
    with pytest.raises(ValueError):
        bed.respond("subscribe", _TX, b"", 0, notify)
    bed.respond("subscribe", _RX, b"", 0, notify)
    assert replies == [
        bytes.fromhex("a50c000001060703"),
        bytes.fromhex("a50b0000006404050000000000002310"),
    ]
    for bad in (
        _WAKE,
        "00d0",
        "00c0",
        "07051e050107000101",
        "5af003026500a5",
        "5ae00401080000a5",
        "5ae00406020201a5",
        "5ae00406030200a5",
        "5ae00406010100a5",
        "5ae00407040000a5",
        "5ae00402ff8000a5",
    ):
        with pytest.raises(ValueError):
            send(bad)
    assert len(replies) == 2
    send("5af003023700a5")
    assert replies[-1][8] == 55
    send("5a0103103000a5")
    send("5a0103103000a5")
    with pytest.raises(ValueError, match="before STOP"):
        send("5a0103103001a5")
    send(_STAR_STOP)
    assert not replies[-1][17]
    assert not bed.intended(
        "probe:timer_20",
        "ValueError",
        "Sleepy's massage timer requires active massage",
        declared=True,
    )
    assert not bed.intended("massage_timer_20", "ValueError", "unknown refusal", declared=True)
    assert not bed.intended(
        "fault:link_loss", "ConnectionError", "GATT link lost during write", declared=True
    )


@pytest.mark.parametrize(
    ("sid", "invalid"),
    [("sleepys_box15", "e6fe16010000000005"), ("sleepys_box24", "a55a0000002001")],
)
def test_historical_receivers_check_shape_and_release(sid: str, invalid: str) -> None:
    _, layout = wire_inputs.case(sid)
    recipe = build(Route(sid, None, "ignored", layout, {}))
    assert recipe
    tx, drive, stop = _LEASES[sid]

    def send(frame: str, action: str = "write") -> None:
        recipe.bed.respond(action, tx, bytes.fromhex(frame), 0, lambda *_: pytest.fail("no RX"))

    with pytest.raises(ValueError, match="invalid historical"):
        send(invalid)
    send(drive)
    with pytest.raises(ValueError, match="without STOP"):
        send("", "before")
    send(stop)
    send("", "before")


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("sid", _LEASES)
def test_lease_session_and_feedback(sid: str, instant: int) -> None:
    snapshot = wire_store.load(family="sleepys")
    case = snapshot["scenarios"][sid]
    info, commands = case["info"], case["commands"]
    assert info["receiver"] == "model" and info["time_controls"] == []
    assert info["pulse"] == [10, 100] and not info.get("gaps")
    tx, drive, stop = _LEASES[sid]
    finite = tx != _TX
    app = sid in {_APP, _STAR}
    timeline = wire_contract.timeline(case, snapshot["chars"], instant)
    frames = defaultdict(list)
    for op in timeline.operations:
        if isinstance(op.kind, bool):
            assert op.characteristic == tx
            assert op.kind is (tx in (_FFE9, _1525) or op.payload.hex() == _WAKE)
            frames[op.command].append((op.at_ms - commands[op.command]["at_ms"], op.payload.hex()))
    for end, until in (("expire", 550 if finite else 2000), ("stop", 260 if finite else 1375)):
        name = f"lease:{end}"
        row = commands[name]
        assert row["ended_ms"] == until
        assert row["call"]["mode"] == ("finite_probe" if finite else "stream")
        if not finite:
            assert (row["call"]["duration_ms"], row["call"]["renew_after_ms"]) == (1200, 800)
            assert row["call"].get("pulse_lease", False) is not app
        presses = [(ms, drive) for ms in range(0, until, 107)]
        assert row["before_release"] == len(presses)
        # The app acknowledges cleanup to the scheduler. The older receivers
        # also send the separately requested STOP when preempted.
        releases = [(until, stop)]
        if not app and end == "stop":
            releases.append((until + 7, stop))
        if stop == _STAR_STOP and end == "stop":
            # The pressed Stop sends its own STOP and ends with the app's interrupt.
            releases = [(until, stop), (until + 7, stop), (until + 14, "5a010310301fa5")]
        assert frames[name] == presses + releases

    if finite:
        assert info["no_lease"] and not timeline.device and not timeline.published
        assert frames["preset_flat"][0][1] == (
            "e6fe160000000800fd" if tx == _FFE9 else "05020800000000"
        )
        assert commands["memory_recall_1"]["status"] == "no_writes"
        return

    _check_recovery(case, timeline, app=app)
    reported = _check_reports(sid, timeline, info["interrupted_writes"][0][0])
    if app:
        rows = _routes("BOX24" if sid == _APP else "BOX25_STAR")
        for name in commands:
            if name.startswith("hold_"):
                builder = name.removeprefix("hold_")
                raw = bytes.fromhex(rows[builder]["wire_hex"]).hex()
                expected = [*((t, raw) for t in range(0, 1000, 107)), (1000, stop)]
                if sid == _STAR and builder.startswith("massageMode"):
                    # The app asks for the massage state 300 ms after a mode.
                    expected.append((1307, rows["queryMassage"]["wire_hex"].replace(" ", "").lower()))
                assert frames[name] == expected
        for direction, payload in (("on", "05020002100000"), ("off", "05020002800000")):
            assert frames[f"switch:sleepys_app_motion_sensor={direction}"] == [
                (t, payload) for t in range(0, 5000, 107)
            ]

    if sid == _APP:
        assert not reported
        for axis in range(3):
            for target in (0, 100):
                assert frames[f"number:sleepys_app_target_axis_{axis}={target}"] == [
                    (0, f"03f0{axis:02x}{target:02x}00"),
                    (7, _N_STOP),
                ]
        assert frames["lights_off"] == [
            *((t, "08020002000000000000") for t in range(0, 3000, 100)),
            (3000, _N_STOP),
        ]
        assert frames["button:sleepys_app_query_position"] == [(0, "00d0")]
        assert frames["after_reconnect:refresh"] == [
            (0, drive),
            (107, drive),
            (214, drive),
            (300, stop),
        ]
        assert commands["select:sleepys_app_massage_mode=steady"]["status"] == "no_writes"
        assert frames["probe:steady_from_off"] == [
            (0, "05020200000000"),
            (300, "08020000000000080000"),
        ]
        for mode, key in (("pulse", "08020000000000100000"), ("wave", "08020000000000200000")):
            assert frames[f"select:sleepys_app_massage_mode={mode}"] == [
                (0, "05020200000000"),
                (300, key),
                *((t, "050200000c0000" if t % 400 else _N_STOP) for t in range(600, 2200, 200)),
            ]
        return
    star = stop == _STAR_STOP
    query = "5ab000a5" if star else "00d0"
    assert frames["probe:lumbar_55"] == [(0, "5af003023700a5" if star else "03f0023700")]
    for name in ("probe:position_readback", "after_reconnect:refresh"):
        assert frames[name] == [(0, query)]
        assert reported[name] == reported["probe:lumbar_55"]
        assert reported[name][0][2] == 55
    for name in ("lease:expire", "lease:stop"):
        first, last = reported[name][0], reported[name][-1]
        assert first[1:] == last[1:] and (last[0] > first[0] if app else last[0] < first[0])
    if not app:
        flat = "5a0103103010a5" if star else "05020800000000"
        assert frames["preset_flat"] == [(0, flat), (107, flat), (214, flat), (321, stop)]
        assert reported["preset_flat"] == [(0, 0, 0)]
        save = "5a0103103094a5" if star else "05020801000000"
        assert frames["memory_program_1"] == [(n * 107, save) for n in range(110)]
        assert reported["memory_recall_2"] == reported["memory_recall_1"]
        if star:
            assert frames["light_color"] == [(0, "5ae00402ff8000a5")]
        else:
            assert not frames["light_color"]


def _check_recovery(case: dict, timeline: wire_contract.Timeline, *, app: bool) -> None:
    info, commands = case["info"], case["commands"]
    for name in ("connect", "reconnect:fault:link_loss"):
        setup = [(_TX, True, _WAKE), (_RX, "notify", "")]
        if app:
            setup.extend([(_VENDOR, "read", ""), (_REVISION, "read", "")])
        assert [
            (op.characteristic, op.kind, op.payload.hex())
            for op in timeline.operations
            if op.command == name
        ] == setup
    fault = commands["fault:link_loss"]
    assert fault["intended"] and fault["elapsed_ms"] == 7
    [(interrupted, ended)] = info["interrupted_writes"]
    assert timeline.operations[interrupted - 1].command == "fault:link_loss"
    assert ended == fault["at_ms"] + 7
    assert [
        fault["at_ms"] + 3,
        "before:fault:link_loss",
        "disconnect",
        "-",
        "",
        "link_loss",
    ] in timeline.device
    assert commands["reconnect:fault:link_loss"]["call"]["first_handle"] == 257
    assert commands["after_reconnect:refresh"]["status"] == "ok"
    if app:
        assert [r[2:4] for r in timeline.device if r[2] in {"value", "read_error"}] == [
            ["value", _VENDOR],
            ["value", _REVISION],
            ["value", _VENDOR],
            ["read_error", _REVISION],
        ]


def _check_reports(sid: str, timeline: wire_contract.Timeline, interrupted: int) -> dict:
    reported = defaultdict(list)
    for ordinal, (at, trigger, kind, uuid, payload, *rest) in enumerate(timeline.device, 1):
        if kind != "notify":
            continue
        request = timeline.operations[trigger - 1]
        assert uuid == _RX and trigger != interrupted
        assert rest == [int(trigger > interrupted)]
        assert at == request.at_ms + (0 if request.kind == "notify" else 7)
        values = {
            row[3]: row[4] for row in timeline.published if row[1] == ordinal and row[0] == at
        }
        packet = bytes.fromhex(payload)
        if packet[:2] == b"\xa5\x0c":
            assert values["sleepys_app_field_0x7b"] == (17 if sid == _APP else 19)
            assert values["sleepys_app_field_0x67"] == 1
        elif packet[:3] == b"\xa5\x0b\x0e":
            assert sid == _APP
            assert values == {
                "sleepys_app_field_0x0b": 10,
                "sleepys_app_field_0x23": 1,
                "sleepys_app_field_0x13": 3,
                "sleepys_app_field_0x1b": 4,
            }
        elif packet[:2] == b"\xa5\x0d":
            assert sid != _APP
            position = tuple(values[k] for k in ("head", "feet", "lumbar"))
            assert position == (packet[4], packet[6], packet[8])
            if sid == _STAR:
                assert values["sleepys_app_field_0x5f"] == int(packet[17] == 0)
                assert tuple(values[f"sleepys_app_position_axis_{i}"] for i in range(3)) == position
            reported[request.command].append(position)
        else:
            assert sid != _APP and packet[:2] == b"\xa5\x0b"
            seconds = int.from_bytes(packet[4:6], "big")
            if seconds:
                assert values["massage_timer"] == (seconds + 599) // 600 * 10
            if sid == _STAR:
                assert values["sleepys_app_field_0x4b"] == packet[14] & 15
                assert values["sleepys_app_field_0x53"] == packet[14] >> 4
                assert values["sleepys_app_field_0x47"] == int(bool(packet[14] & 15))
            else:
                assert values["massage_active"] is bool(seconds)
    return reported


@pytest.mark.parametrize("instant", [0, 1])
def test_star_light_and_massage_callers_require_feedback(instant: int) -> None:
    snapshot = wire_store.load(family="sleepys")
    case = snapshot["scenarios"][_STAR]
    delta = case["info"].get("second", {}).get("commands", {}) if instant else {}
    commands = dict(wire_contract.ordered(case["commands"], delta))
    trace = wire_contract.timeline(case, snapshot["chars"], instant)
    frames = defaultdict(list)
    for op in trace.operations:
        if isinstance(op.kind, bool):
            frames[op.command].append(op.payload.hex())
    status = [
        (at, trace.operations[trigger - 1].command, bytes.fromhex(payload))
        for at, trigger, kind, _, payload, *_ in trace.device
        if kind == "notify" and payload.startswith("a50b")
    ]
    replies = {name: packet for _, name, packet in status}

    def refused(name: str) -> None:
        row = commands[name]
        assert row["error"] == "ValueError" and row["intended"] and name not in frames
        last = next(packet for at, _, packet in reversed(status) if at <= row["at_ms"])
        if name.startswith("massage_"):
            assert last[7] & 0x0F == 0
        else:
            assert last[14] & 0x0F == 0

    assert frames["probe:light_on"] == ["5a0103103073a5"]
    assert replies["probe:light_on"][14] == 0x21
    assert frames["probe:brightness_zero"] == ["5ae00400000000a5"]
    assert replies["probe:brightness_zero"][14] == 0x01
    for code, color in enumerate(
        ("white", "red", "orange", "yellow", "green", "blue", "purple"), 1
    ):
        refused(f"select:sleepys_app_light_color={color}")
        name = f"probe:palette_{color}"
        assert frames[name] == [f"5ae00401{code:02x}0000a5"]
        assert replies[name][14] == code
    refused("number:light_level=6")
    refused("number:light_level=0")
    assert frames["probe:slider_6"] == ["5ae00400060000a5"]
    assert replies["probe:slider_6"][14] == 0x67
    assert frames["probe:slider_off"] == ["5a0103103074a5"]
    assert replies["probe:slider_off"][14] == 0
    assert frames["light_level_0"] == ["5ae00400000000a5"]

    assert replies["probe:massage_on"][4:6] == b"\x02\x58"
    assert replies["probe:lights_and_massage"][14] == 0x21
    for level, code in enumerate((0, 2, 3, 4, 5, 6, 7, 8)):
        refused(f"massage_all_{level}")
        name = f"probe:active_intensity_{level}"
        assert frames[name] == [f"5ae00406{code:02x}{code:02x}00a5"]
        assert replies[name][7] == code
        assert replies[name][14] == (0 if level else 0x21)
    for code, minutes in enumerate((10, 20, 30), 1):
        refused(f"massage_timer_{minutes}")
        name = f"probe:timer_{minutes}"
        assert frames[name] == [f"5ae00407{code:02x}0000a5"]
        assert int.from_bytes(replies[name][4:6], "big") == minutes * 60
    assert commands["probe:timer_same"]["status"] == "no_writes"


def test_replay_rejects_stale_position_and_wrong_release() -> None:
    snapshot = wire_store.load(family="sleepys")
    case = snapshot["scenarios"][_STAR]
    trace = wire_contract.timeline(case, snapshot["chars"], 0)
    positions = {
        trace.operations[row[1] - 1].command: row
        for row in case["info"]["device"]
        if row[2] == "notify" and row[4].startswith("a50d")
    }
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire.replay(snapshot, [_STAR], require_full=True)) == {}
        report = positions["probe:position_readback"]
        real = report[4]
        report[4] = positions["lease:stop"][4]
        assert (
            "published at" in runner.run(wire.replay(snapshot, [_STAR], require_full=True))[_STAR]
        )
        report[4] = real
        case["commands"]["lease:expire"]["writes"][-1][3] = _N_STOP
        result = runner.run(wire.replay(snapshot, [_STAR], require_full=True))
        assert "command lease:expire write" in result[_STAR]
