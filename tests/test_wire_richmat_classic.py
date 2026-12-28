"""Frozen Classic app layouts, settings replies and two-instant GATT sessions."""

from __future__ import annotations

import gzip
import json
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, call

import pytest

from custom_components.adjustable_bed.profiles.richmat_stop import OWN_ONE_BYTE_CODES
from scripts import wire_contract, wire_inputs, wire_store
from scripts import wire_snapshot as wire
from scripts.wire_beds import Route
from scripts.wire_beds.richmat_classic import Classic, build
from tests.richmat_key_tables import all_off

_FAMILY = "richmat_classic_apps:"
_FIXTURES = Path(__file__).parent / "fixtures"
_LP = "8ebd4f76-da9d-4b5a-a96e-8ebfbeb622e7"
_FEE9 = "0000fee9-0000-1000-8000-00805f9b34fb"
_NORDIC = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_FFF0 = "0000fff0-0000-1000-8000-00805f9b34fb"
_D44 = "d44bc439-abfd-45a2-b575-9254161296"
_ENDPOINTS = {
    _LP: (_D44 + "00", _D44 + "01"),
    _FEE9: (_D44 + "00", _D44 + "01"),
    "0000fee9-0000-1000-8000-00805f9b34bb": (_D44 + "22", _D44 + "11"),
    _NORDIC: ("6e400002-b5a3-f393-e0a9-e50e24dcca9e", "6e400003-b5a3-f393-e0a9-e50e24dcca9e"),
    _FFF0: ("0000fff2-0000-1000-8000-00805f9b34fb", "0000fff1-0000-1000-8000-00805f9b34fb"),
}
_END = ("6e01006edd", "6e01016ede", "6e01026edf")
_QUERY = [(0, "6e0a000179"), (507, "6e1a000088")]


def _route(name: str) -> Route:
    case, layout = wire_inputs.case(_FAMILY + name)
    return Route(
        case.bed_type,
        case.protocol_variant,
        "ignored-label",
        layout,
        case.entry_data,
        case.receiver_options,
    )


def _bed(name: str) -> Classic:
    recipe = build(_route(name))
    assert recipe is not None and isinstance(recipe.bed, Classic)
    return recipe.bed


@pytest.fixture(scope="module")
def snapshot() -> wire_store.Snapshot:
    return wire_store.load(family="richmat_classic")


def _session(snapshot: wire_store.Snapshot, name: str, instant: int) -> wire_contract.Timeline:
    return wire_contract.timeline(snapshot["scenarios"][_FAMILY + name], snapshot["chars"], instant)


def _frames(stream: wire_contract.Timeline, command: str) -> list[str]:
    return [op.payload.hex() for op in stream.operations if op.command == command and op.payload]


def _writes(stream: wire_contract.Timeline, commands: dict, name: str) -> list[tuple[int, str]]:
    return [
        (op.at_ms - commands[name]["at_ms"], op.payload.hex())
        for op in stream.operations
        if op.command == name and op.payload
    ]


def test_package_tuple_priority_and_current_subscription() -> None:
    route = _route("lp2:AQRM:w0")
    write, notify = _ENDPOINTS[_LP]
    assert build(replace(route, variant="unrecognized")) is None
    assert build(replace(route, entry_data={"product_type": "DXRM"})) is None
    assert build(replace(_route("sleepfunction:YGRM"), variant="dreamlab2")) is None
    # Only LP2's incomplete package tuple falls through to the ordinary FEE9 tuple.
    partial = {"services": {_LP: [write], _FEE9: [write, notify]}}
    fallback = build(replace(route, layout=partial))
    assert fallback and isinstance(fallback.bed, Classic) and fallback.bed.service == _FEE9
    assert build(replace(route, layout={"services": {_LP: [write]}})) is None

    bed, respond = _bed("lp2:AQRM:w0"), Mock()

    def send(value: str) -> None:
        bed.respond_gatt("write", _LP, write, bytes.fromhex(value), 0, respond)

    with pytest.raises(ValueError, match="service"):
        bed.respond_gatt("subscribe", _FEE9, notify, b"", 0, respond)
    with pytest.raises(ValueError, match="before subscription"):
        send("6e02010071")
    bed.respond_gatt("subscribe", _LP, notify, b"", 0, respond)
    with pytest.raises(ValueError, match="missing framed startup"):
        send("6e01002493")
    send("6e02010071")
    with pytest.raises(ValueError, match="invalid Richmat frame"):
        send("6e01002494")
    with pytest.raises(ValueError, match="mobile layout"):
        send("6e01002998")  # Valid 6BRM command, absent from AQRM.
    with pytest.raises(ValueError, match="capability"):
        send("6e0cff0c856e0d2238d5")
    send("6e0a000179")
    send("6e01003cab")
    send("6e01003cab")
    send(_END[0])
    send("6e0a000179")
    assert respond.call_args_list == [
        call(notify, bytes.fromhex("6e0e00037f")),
        call(notify, bytes.fromhex("6e0e00017d")),
    ]
    with pytest.raises(ValueError, match="invalid Richmat frame"):
        send("6e0cff0c856e0d2238d4")
    assert bed.rgb is None
    send("6e0cff0c856e0d2238d5")
    assert bed.rgb == (12, 34, 56)
    bed.respond("disconnect", "-", b"", 0, respond)
    assert not bed.features and bed.lamp
    with pytest.raises(ValueError, match="missing subscription"):
        send("6e0a000179")


def test_lp2_held_key_must_end_before_another_command() -> None:
    bed, respond = _bed("lp2:AQRM:w0"), Mock()
    write, notify = _ENDPOINTS[_LP]
    bed.respond("subscribe", notify, b"", 0, respond)
    bed.respond("write", write, bytes.fromhex("6e02010071"), 300, respond)
    bed.respond("write", write, bytes.fromhex("6e01002493"), 500, respond)
    with pytest.raises(ValueError, match="missing END"):
        bed.respond("before", "-", b"", 650, respond)
    bed.respond("write", write, bytes.fromhex(_END[0]), 650, respond)
    bed.respond("before", "-", b"", 657, respond)
    bed.respond("write", write, bytes.fromhex("6e01002594"), 657, respond)
    bed.respond("disconnect", "-", b"", 660, respond)
    bed.respond("before", "-", b"", 700, respond)


def test_sleepfunction_release_and_two_part_alarm() -> None:
    write, notify = _ENDPOINTS[_FFF0]
    respond = Mock()
    bed = _bed("sleepfunction:DHRM")

    def send(value: str) -> None:
        bed.respond("write", write, bytes.fromhex(value), 0, respond)

    bed.respond("subscribe", notify, b"", 0, respond)
    send("6e02010071")
    send("6e01012494")
    with pytest.raises(ValueError, match="changed mode"):
        send(_END[0])
    send(_END[1])
    assert bed.active is None
    with pytest.raises(ValueError, match="out-of-order"):
        send("6e08010178")  # DHRM lacks an alarm checkbox.
    bed = _bed("sleepfunction:YGRM")
    bed.respond("subscribe", notify, b"", 0, respond)
    send("6e02010071")
    with pytest.raises(ValueError, match="out-of-order"):
        send("6e05dd0050")
    send("6e08010178")
    with pytest.raises(ValueError, match="out-of-order"):
        send("6e060045b9")
    send("6e05dd0050")
    with pytest.raises(ValueError, match="missing alarm high"):
        send("6e0a000179")
    with pytest.raises(ValueError, match="alarm countdown"):
        send("6e06004cc0")  # This layout's only alarm action is Zero G.
    assert bed.alarm is None
    send("6e05dd0050")
    send("6e060045b9")
    assert bed.alarm == (221, 0x45)
    send("6e05000073")
    send("6e06000074")
    assert bed.alarm is None
    assert respond.call_args_list == [
        call(notify, bytes.fromhex(frame)) for frame in ("6e09010078", "6e07010177", "6e07010278")
    ]


@pytest.mark.parametrize("instant", [0, 1])
def test_endpoints_triggering_requests_and_renewed_holds(
    snapshot: wire_store.Snapshot, instant: int
) -> None:
    for sid, case in snapshot["scenarios"].items():
        info, commands = case["info"], case["commands"]
        setup = info["setup"]
        app = setup["protocol_variant"]
        if app == "genesis":
            # It has its own endpoints and pace: tests/test_wire_richmat_page_apps.py.
            continue
        services = dict(setup["gatt"]["services"])
        stream = wire_contract.timeline(case, snapshot["chars"], instant)
        service = _LP if _LP in services else next(iter(services))
        write, notify = _ENDPOINTS[service]
        response = app != "axisdrive" and sid != _FAMILY + "props_wwr"
        if service == _LP:
            assert list(services) == [_FEE9, _LP]
            assert info["gatt_services"] == {
                str(n): _LP for n in range(1, len(stream.operations) + 1)
            }
        for op in stream.operations:
            if op.kind == "notify":
                assert op.characteristic == notify
            else:
                assert op.characteristic == write and op.kind is response, (sid, op)
        for at, trigger, kind, uuid, reply, subscriber in stream.device:
            if kind == "disconnect":
                continue
            request = stream.operations[trigger - 1]
            assert kind == "notify" and uuid == notify
            assert subscriber == sum(o.kind == "notify" for o in stream.operations[:trigger]) - 1
            assert at == request.at_ms + (0 if request.kind == "notify" else 7)
            if request.kind == "notify":
                assert app == "dynasty" and reply == "6e0e00037f"
            elif reply.startswith("6e90"):
                assert app == "coastersleep" and request.payload.hex() in {
                    "6e01000170",
                    "6e01000271",
                    _END[0],
                }
            elif reply.startswith("6e07"):
                assert request.payload.startswith(b"\x6e\x06")
            else:
                assert (
                    reply
                    in {
                        "6e08010178": {"6e09010078"},
                        "6e0a000179": {"6e0e00037f", "6e0e00017d"},
                        "6e1a000088": {"6e1a000189"},
                        "6e94000002": {"6e94000102030406000c32035a0a00b7"},
                    }[request.payload.hex()]
                )

        for ending, deadline in (("expire", 2000), ("stop", 1375)):
            label = "lease:" + ending
            row = commands[label]
            assert row["call"]["duration_ms"] == 1200 and row["call"]["renew_after_ms"] == 800
            assert row["ended_ms"] == deadline
            frames = _writes(stream, commands, label)
            motion, release = frames[: row["before_release"]], frames[row["before_release"] :]
            frame = motion[0][1]
            assert len(motion) > 2 and all(value == frame for _, value in motion)
            assert motion[0][0] == 0 and 800 < motion[-1][0] < deadline
            if app in {"lp2", "sleepfunction"}:
                tick = 177 if app == "lp2" and service == _NORDIC else 157
                assert motion == [(at, frame) for at in range(0, deadline, tick)]
            end = "6e" if service == _NORDIC else _END[bytes.fromhex(frame)[2]]
            expected = [(deadline + 50, end)]
            assert release[:1] == expected, sid
            if ending == "stop":
                if sid == _FAMILY + "tss_remote:GVRM:n1":
                    # The held massage key leaves the position running.
                    assert release[1:] == [(1432, "31"), (1582, "31"), (1739, "6e")]
                    continue
                # SleepFunction's Stop is for every mode it exposes.
                ends = list(_END[:2]) if sid == _FAMILY + "sleepfunction:DHRM" else [end]
                pressed = [*map(all_off, ends), *ends]
                layout = sid.split(":")[2] if sid.count(":") > 1 else ""
                if layout == "FWRM":  # A desk.
                    pressed = [end]
                elif service == _NORDIC and layout in OWN_ONE_BYTE_CODES:
                    # AxisDrive and Maxprime consume the interrupted operation's cleanup.
                    pressed = [] if app in {"axisdrive", "maxprime"} else [end]
                    if layout == "GVRM":  # A position still runs, and this is its Head up.
                        pressed = ["31", "31", "6e"]
                assert [value for _, value in release[1:]] == pressed, sid
            else:
                assert len(release) == 1, sid


@pytest.mark.parametrize("instant", [0, 1])
def test_lp2_layout_vectors_and_direct_settings(
    snapshot: wire_store.Snapshot, instant: int
) -> None:
    with gzip.open(_FIXTURES / "lp2" / "controls.json.gz") as file:
        controls = json.load(file)
    for suffix, count in (("6BRM", 6), ("6BRM:nordic", 6), ("APRM", 28), ("AQRM:w0", 13)):
        name = "lp2:" + suffix
        commands = snapshot["scenarios"][_FAMILY + name]["commands"]
        stream = _session(snapshot, name, instant)
        product = suffix.split(":")[0]
        raw = suffix.endswith(":nordic")
        transport = "P1_RAW_OPCODE" if raw else "P2_WI_LINKE_FRAMED"
        matched = 0
        for layout, node, _, route, mode, event, _, _, value in controls:
            if (layout, route, mode) != (product, transport, 0) or not value:
                continue
            command = f"button:richmat_classic_{node}"
            if product == "6BRM":
                command += "_raw" if raw else "_framed"
            elif product == "APRM" and node == 22:
                command = "switch:lp2_massage=on"
            elif product == "APRM" and node == 23 and event == "long_threshold":
                command = "switch:lp2_massage=off"
            frames = _frames(stream, command)
            assert frames[-1] == ("6e" if raw else _END[0])
            assert set(frames[:-1]) == {value.lower()}, command
            matched += 1
        assert matched == count
        if raw:
            assert _frames(stream, "connect") == []
            denied = commands["settings:before_query"]
            assert denied["intended"] and denied["writes"] == []
            assert (
                denied["step"]
                < commands["settings:query"]["step"]
                < commands["settings:rgb"]["step"]
            )
        else:
            assert _writes(stream, commands, "connect") == [
                (300, "6e02010071"),
                (307, "6e0a000179"),
                (814, "6e1a000088"),
            ]
        # LP2 TV24 and TV06, then the three separate 150 ms aroma writes.
        assert _writes(stream, commands, "settings:query") == _QUERY
        assert _frames(stream, "settings:rgb") == ["6e0cff0c856e0d2238d5"]
        assert _frames(stream, "settings:timer") == ["6e0b012ca6"]
        assert _writes(stream, commands, "settings:aroma") == [
            (0, "6e1b003cc5"),
            (157, "6e1c00018b"),
            (314, "6e1d000c97"),
        ]


@pytest.mark.parametrize("instant", [0, 1])
def test_sleepfunction_legacy_operand_dual_modes_and_null_short(
    snapshot: wire_store.Snapshot,
    instant: int,
) -> None:
    with gzip.open(_FIXTURES / "sleepfunction" / "frames.json.gz") as file:
        controls = {row["expected_bytes"] for row in json.load(file) if row["builder"] == "command"}
    for product, count in (("6BRM:nordic", 6), ("DXRM", 7), ("DHRM", 52), ("YGRM", 27)):
        name = "sleepfunction:" + product
        commands = snapshot["scenarios"][_FAMILY + name]["commands"]
        stream = _session(snapshot, name, instant)
        keys = {
            op.payload.hex()
            for op in stream.operations
            if len(op.payload) == 1 or op.payload.startswith(b"\x6e\x01")
        } - {"6e", "47", *_END, *map(all_off, _END)}  # Without Stop's keys.
        assert len(keys) == count and keys <= controls
        if product != "YGRM":
            assert commands["lights_on"]["intended"]
            assert _frames(stream, "lights_off") == ["6e0cff00796e0d00007b"]
            assert _frames(stream, "light_color") == ["6e0cffff786e0d8000fb"]
        if product == "6BRM:nordic":
            assert _frames(stream, "hold_sleepfunction_1_0_53") == ["34"] * 7 + ["6e"]
        elif product == "DXRM":
            # SF-AUD-001. Status 3 has no short payload here. UP still selects END.
            for value, frame in (("on", "6e0100bc2b"), ("off", "6e0100bd2c")):
                assert _writes(stream, commands, f"switch:sleepfunction_7_9={value}") == [
                    (3000, frame),
                    (3057, _END[0]),
                ]
        elif product == "DHRM":
            for mode, frame in enumerate(("6e01002493", "6e01012494")):
                assert _frames(stream, f"hold_sleepfunction_8_{mode}_53") == [frame] * 7 + [
                    _END[mode]
                ]
            assert _writes(stream, commands, "button:sleepfunction_7_1_53_long") == [
                (3000, "6e010166d6"),
                (3157, _END[1]),
            ]
            assert _writes(stream, commands, "stop_all") == [
                (0, all_off(_END[0])), (7, all_off(_END[1])), (164, _END[0]), (221, _END[1])
            ]


@pytest.mark.parametrize("name", ["lp2:AQRM:w0", "sleepfunction:YGRM"])
def test_lost_write_and_new_subscription(snapshot: wire_store.Snapshot, name: str) -> None:
    case = snapshot["scenarios"][_FAMILY + name]
    stream = _session(snapshot, name, 0)
    commands = case["commands"]
    lost = commands["fault:link_loss"]
    assert lost["intended"] and _frames(stream, "fault:link_loss") == ["6e01002493"]
    assert [row for row in stream.device if row[2] == "disconnect"] == [
        [lost["at_ms"] + 3, "before:fault:link_loss", "disconnect", "-", "", "link_loss"]
    ]
    ordinal, completed = case["info"]["interrupted_writes"][0]
    assert stream.operations[ordinal - 1].command == "fault:link_loss"
    assert completed == lost["at_ms"] + 7
    assert _frames(stream, "reconnect:fault:link_loss") == _frames(stream, "connect")
    assert _frames(stream, "after_reconnect:hold") == ["6e01002493"] * 3 + [_END[0]]
    lamp = [(r[4], r[5]) for r in stream.device if r[4].startswith("6e0e")]
    if name.startswith("lp2"):
        # The toggle changes the next query, then a nonblack RGB write turns it back on.
        assert lamp == [("6e0e00037f", 0), ("6e0e00017d", 0), ("6e0e00037f", 1)]
    else:
        assert lamp == [("6e0e00037f", 1)]
        assert commands["light_color"]["intended"] and commands["lights_off"]["intended"]
        assert _frames(stream, "after_reconnect:color") == ["6e0cff00796e0dff007a"]
        assert _frames(stream, "after_reconnect:light_off") == ["6e0cff00796e0d00007b"]
        assert [
            (key, value)
            for _, _, _, key, value in stream.published
            if key in {"under_bed_lights_rgb", "under_bed_lights_on"}
        ][-3:] == [
            ("under_bed_lights_rgb", [0, 255, 0]),
            ("under_bed_lights_on", True),
            ("under_bed_lights_on", False),
        ]
    for n, event in enumerate(stream.device, 1):
        if event[2] == "disconnect" or event[4].startswith("6e0e"):
            assert any(
                at == event[0]
                and trigger == n
                and key == "richmat_classic_state"
                and value["light_capable"] is (event[2] == "notify")
                for at, trigger, _, key, value in stream.published
            )


@pytest.mark.parametrize("instant", [0, 1])
def test_local_alarms_and_replies(snapshot: wire_store.Snapshot, instant: int) -> None:
    seen = 0
    for sid, case in snapshot["scenarios"].items():
        info = case["info"]
        commands = case["commands"]
        if sid == _FAMILY + "superior:YGRM":
            assert commands["alarm:enabled"]["call"]["data"] == {
                "operation": "alarm",
                "action": "node_9",
                "local_time": [6, 45],
            }
        elif "alarm" not in info["time_controls"] or "alarm:set" in commands:
            # tests/test_wire_richmat_page_apps.py checks the apps that use Set alarm.
            assert "alarm:enabled" not in commands
            continue
        else:
            alarm = commands["alarm:enabled"]["call"]["args"][0]["alarm"]
            assert alarm["enabled"] and (alarm["hour"], alarm["minute"]) == (6, 45)
        seen += 1
        app = info["setup"]["protocol_variant"]
        stream = wire_contract.timeline(case, snapshot["chars"], instant)
        # 03:04 UTC gives 221 minutes. Kathmandu starts at 02:19:56.
        # AxisDrive uses the reference instant and the others cross 02:20.
        low = "6e05dd0050"
        if instant:
            low = "6e050a007d" if app == "axisdrive" else "6e0509007c"
        high = ("6e060045b9", "6e060145ba")
        if info["setup"]["entry_data"]["product_type"] == "ZIRM":
            high = ("6e06004cc0", "6e06014cc1")
        assert _writes(stream, commands, "alarm:enabled") == [(0, low), (307, high[instant])]
        assert _writes(stream, commands, "alarm:cancel") == [(0, "6e05000073"), (307, "6e06000074")]
        replies = [(n, e) for n, e in enumerate(stream.device, 1) if e[4].startswith("6e07")]
        assert [event[4] for _, event in replies] == ["6e07010177", "6e07010278"]
        for (n, event), enabled in zip(replies, (True, False), strict=True):
            assert stream.operations[event[1] - 1].command == (
                "alarm:enabled" if enabled else "alarm:cancel"
            )
            values = {
                key: val
                for at, trigger, _, key, val in stream.published
                if at == event[0] and trigger == n
            }
            if app == "maxprime":
                assert values["maxprime_alarm_enabled"] is enabled
            elif app == "innova2":
                assert values["richmat_classic_state"]["alarm_available"]
            elif app == "sleepfunction":
                assert values["richmat_classic_state"]["last_notification"] == event[4]
            elif app == "tss_remote":
                assert values["richmat_classic_state"]["alarm_acknowledged"] is enabled
            else:
                assert values["richmat_classic_state"]["alarm_enabled"] is enabled
    assert seen == 15


def test_coastersleep_fwrm_desk_units_and_direction(snapshot: wire_store.Snapshot) -> None:
    # caller_vectors.json, desk-init-response. Subsequent motion is synthetic.
    name = "coastersleep:FWRM"
    commands = snapshot["scenarios"][_FAMILY + name]["commands"]
    stream = _session(snapshot, name, 0)
    assert _writes(stream, commands, "connect") == [(0, "6e94000002"), (307, "6e94000002")]
    assert [e[4] for e in stream.device[:2]] == ["6e94000102030406000c32035a0a00b7"] * 2
    readings = {
        trigger: value for _, trigger, _, key, value in stream.published if key == "desk_height"
    }
    assert readings[1] == readings[2] == 100.0
    assert not any(row[2] == "position" for row in stream.published)
    for node, operand, last in ((28, "6e01000170", 102.2), (30, "6e01000271", 100.0)):
        label = f"hold_richmat_classic_{node}"
        assert _frames(stream, label) == [operand] * 8 + [_END[0]]
        heights = []
        for n, event in enumerate(stream.device, 1):
            if stream.operations[event[1] - 1].command == label:
                frame = bytes.fromhex(event[4])
                assert frame[:4] == bytes.fromhex("6e900000") and sum(frame[:-1]) & 255 == frame[-1]
                assert readings[n] == (100 * frame[4] + frame[5]) / 10
                heights.append(readings[n])
        assert heights == sorted(heights, reverse=node == 30)
        assert heights[-1] == last


def test_only_expected_probes_are_explained(snapshot: wire_store.Snapshot) -> None:
    for sid, case in snapshot["scenarios"].items():
        for name, row in case["commands"].items():
            if not row.get("intended"):
                continue
            bed = _bed(sid.removeprefix(_FAMILY))
            error, detail = row.get("error", row["status"]), row.get("detail", "")
            declared = row["call"].get("expect") == "supported"
            assert bed.intended(name, error, detail, declared=declared) == row["intended"]
            assert bed.intended(name, "KeyError", detail, declared=declared) is None
            assert bed.intended(name, error, detail + "!", declared=declared) is None
            assert bed.intended(name, error, detail, declared=not declared) is None
            assert bed.intended("unrelated", error, detail, declared=declared) is None
    # Same app and error, different layout with a working toggle.
    other = _bed("sleepfunction:DHRM")
    assert (
        other.intended(
            "lights_toggle",
            "ServiceValidationError",
            "Choose a control available for the current bed layout and connection.",
            declared=False,
        )
        is None
    )


def test_layout_controls_and_selector_counterparts(snapshot: wire_store.Snapshot) -> None:
    for name, command, expected in [
        ("dynasty:6BRM:nordic", "hold_richmat_classic_1", "34"),
        ("innova2:6BRM", "hold_richmat_classic_1", "6e01002493"),
        ("innova2:BRRM", "lights_off", "6e01003cab"),
        ("bedsmart:DHRM", "lights_toggle", "6e01003cab"),
        ("axisdrive:YGRM:w1", "lights_off", "6e01003cab"),
        ("jerome2:DXRM:nordic", "light_color", "6e0cffff786e0d8000fb"),
        ("tss_remote:ZIRM:w1", "lights_off", "6e01003cab"),
        ("avocadoecobase:GORM:nordic", "hold_richmat_classic_6", "43"),
        ("props_wwr", "lease:expire", "6e010243b4"),
    ]:
        assert _frames(_session(snapshot, name, 0), command)[0] == expected
    for name in ("homezone:E3RM", "innova2:E3RM", "powercool:E3RM:nordic", "tss_remote:GVRM:n1"):
        commands = snapshot["scenarios"][_FAMILY + name]["commands"]
        reset = commands["lease:setup"]
        assert reset["step"] + 1 == commands["lease:expire"]["step"]
        assert reset["call"]["value"] == ("head" if name.startswith("tss_remote:") else "recall")
    name = "superior:YGRM"
    stream = _session(snapshot, name, 0)
    commands = snapshot["scenarios"][_FAMILY + name]["commands"]
    assert _writes(stream, commands, "settings:query") == [
        (0, "6e08010178"),
        (507, "6e0a000179"),
        (1014, "6e1a000088"),
    ]
    select = commands["select:richmat_classic_hold=hold"]["step"]
    for node, frame in [
        (9, "6e010066d5"),
        (13, "6e010069d8"),
        (18, "6e01002b9a"),
        (19, "6e010064d3"),
        (20, "6e01002c9b"),
    ]:
        denied = commands[f"button:richmat_classic_{node}"]
        admitted = f"hold:save_{node}"
        assert denied["intended"] and denied["writes"] == []
        assert denied["step"] < select < commands[admitted]["step"]
        assert _writes(stream, commands, admitted) == [(0, frame), (157, _END[0])]


async def test_replay_detects_valid_but_wrong_alarm_acknowledgement() -> None:
    snapshot = wire_store.load(family="richmat_classic")
    sid = _FAMILY + "maxprime:Y6RM:wrapped"
    assert await wire.replay(snapshot, [sid], require_full=True) == {}
    reply = snapshot["scenarios"][sid]["info"]["device"][-2]
    assert reply[4] == "6e07010177"
    reply[4] = "6e07010278"
    failure = await wire.replay(snapshot, [sid], require_full=True)
    assert "maxprime_alarm_enabled" in failure[sid]
