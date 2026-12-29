"""ErgoBQ P1 authentication, latched travel and typed direct-bed reports."""

import json
from collections import defaultdict
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.ergobq import build

_SERVICE = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_AUTH = "55aa000300040101313248e3"
_EMPTY = "55aa00030002010192aa"
_CLOCK = ("55aa000c0006695735a501009eda", "55aa000c00066a57eef001169771")
_FEATURES = "55aa000000000614"
_QUERY = "55aa00020000c6b5"
_UP = "55aa000400080102000400000041f3c7"
_DOWN = "55aa000400080102000400000000c307"
_STOP = "55aa000400050501000101813c"
_RECONNECT = "reconnect:fault:link_loss"
_ROUTES = ("ergobq", "ergobq:four_motor")
_VECTORS = {
    v["id"]: v["expected_bytes"]
    for v in json.loads((Path(__file__).parent / "fixtures/ergobq/vectors.json").read_bytes())
}
_UPDATE_VECTORS = {
    v["id"]: v["expected_bytes"]
    for v in json.loads((Path(__file__).parent / "fixtures/ergobq/vectors_1_9.json").read_bytes())
}


@pytest.mark.parametrize("instant", (0, 1))
@pytest.mark.parametrize("sid", _ROUTES)
def test_authenticated_writes_and_release(sid: str, instant: int) -> None:
    snapshot = wire_store.load(family="ergobq")
    case = snapshot["scenarios"][sid]
    wire_store.require_full(case)
    info = case["info"]
    rows = dict(
        wire_contract.ordered(case["commands"], info["second"]["commands"] if instant else {})
    )
    ops, device, _ = wire_contract.timeline(case, snapshot["chars"], instant)
    four = sid == "ergobq:four_motor"
    assert info["time_controls"] == ["clock"] and not info.get("interrupted_writes")
    assert info["setup"]["gatt"] == {
        "services": [[_SERVICE, [_TX, _RX]]],
        "properties": {_TX: ["write" if four else "write-without-response"], _RX: ["notify"]},
    }
    writes: dict[str, list[tuple[int, str]]] = defaultdict(list)
    for op in ops:
        if op.kind == "notify":
            assert op.characteristic == _RX and op.command in ("connect", _RECONNECT)
        elif op.kind == "disconnect":
            assert op.command == "association:unlink"
        else:
            assert op.kind is four and op.characteristic == _TX
        writes[op.command].append((op.at_ms - rows[op.command]["at_ms"], op.payload.hex()))

    # UTC epoch + sign + twice the whole half-hour count (Kathmandu => 0x16).
    sync, again = (
        (
            ("55aa000c0006695735b701009b7a", "55aa000c00066a57ef02011698d1"),
            ("55aa000c0006695735cd0100425b", "55aa000c00066a57ef1801165ff0"),
        )
        if four
        else (
            ("55aa000c0006695735b301005a3b", "55aa000c00066a57eefe01165410"),
            ("55aa000c0006695735c40100408b", "55aa000c00066a57ef0f01165b40"),
        )
    )
    for key, clock in (("connect", _CLOCK[instant]), (_RECONNECT, again[instant])):
        assert writes[key] == [
            (0, ""),
            (500, _EMPTY if four else _AUTH),
            (507, clock),
            (1007, _FEATURES),
            (2507, _QUERY),
        ]
    assert writes["sync_clock"] == [(0, sync[instant])]
    assert writes["button:ergobq_metadata"] == [(0, "55aa00010001006306")]
    assert rows[_RECONNECT]["handles"] == [[258, _TX], [259, _RX]]
    if four:
        assert writes["hold_3_up"] == [(0, "55aa000400080302000400000023c3c7"), (1007, _STOP)]
        assert writes["hold_4_up"] == [(0, "55aa0004000804020004000000915006"), (1007, _STOP)]
        assert writes["association:unlink"] == [(0, "55aa00030002000203eb"), (7, "")]
        assert device[-1][1:] == [len(ops), "disconnect", "-", ""]
    else:
        assert "hold_3_up" not in rows and "hold_4_up" not in rows

    # Standalone packed DP54 exists at the generic bridge only. The app
    # uses this shape in schedule data and as feedback on this route.
    sent = {op.payload.hex() for op in ops}
    missing = {name for name, frame in _VECTORS.items() if frame not in sent}
    assert missing == ({"P1-packed-light", "p1-auth-example"} if four else {"P1-packed-light"})
    assert writes["button:ergobq_sync_b_a"] == [(0, "55aa0004000a09040001020a0400010110ee")]
    assert writes["massage:both"][1] == (7, "55aa000400100c0000040105033c0e0000040105033c2802")
    assert writes["massage:head"][-1] == (14, "55aa000400080c0000040103000f6254")
    assert writes["schedule:custom"] == [
        (0, "55aa0004001c29000018010200071e000000000000000000000000000032ff001005b20c")
    ]
    assert writes["schedule:saved_mode"] == [(0, "55aa0004000b29000007020102062d010b4d0e")]
    assert writes["schedule:delete"] == [
        (0, "55aa0004001c29000018010000071e000000000000000000000000000032ff001005cb95")
    ]
    assert writes["program:run"] == [(0, "55aa000400083d0000040b0000006625")]
    assert writes["program:stop"] == [(0, "55aa000400083d000004030000000627")]

    assert writes["number:ergobq_target_1=0"] == [(0, _DOWN)]
    for key, elapsed, releases in (
        ("lease:expire", 2000, [2000]),
        ("lease:stop", 1375, [1375, 1382]),
    ):
        row = rows[key]
        assert row["call"]["mode"] == "latched"
        assert (row["call"]["duration_ms"], row["call"]["renew_after_ms"]) == (1200, 800)
        assert (row["ended_ms"], row["before_release"]) == (elapsed, 1)
        assert writes[key] == [(0, _DOWN), *((t, _STOP) for t in releases)]
    loss = rows["fault:link_loss"]
    assert loss["status"] == "ok" and loss["elapsed_ms"] == 1007
    assert writes["fault:link_loss"] == [(0, _UP)]
    assert [
        loss["at_ms"] + 355,
        "before:fault:link_loss",
        "disconnect",
        "-",
        "",
        "link_loss",
    ] in device
    assert writes["after_reconnect:head_down"] == [(0, _DOWN), (1007, _STOP)]


@pytest.mark.parametrize("instant", (0, 1))
@pytest.mark.parametrize("sid", _ROUTES)
def test_travel_and_persisted_reports(sid: str, instant: int) -> None:
    snapshot = wire_store.load(family="ergobq")
    case = snapshot["scenarios"][sid]
    ops, device, published = wire_contract.timeline(case, snapshot["chars"], instant)
    rows = dict(
        wire_contract.ordered(
            case["commands"], case["info"]["second"]["commands"] if instant else {}
        )
    )
    events: dict[str, list[int]] = defaultdict(list)
    for index, (at, trigger, kind, uuid, packet, *extra) in enumerate(device, 1):
        if kind == "disconnect":
            continue
        op = ops[trigger - 1]
        command = op.payload[3]
        assert (kind, uuid) == ("notify", _RX)
        assert extra == [int(rows[op.command]["step"] >= rows[_RECONNECT]["step"])]
        assert packet[6:8] == {1: "01", 2: "05", 3: "03", 4: "05"}[command]
        if command == 3:
            assert packet == "55aa00030001011bc6"
        if command != 4:
            assert at == op.at_ms + 7
        events[op.command].append(index)

    def state(name: str, n: int = -1) -> dict:
        index = events[name][n]
        return {
            key: value
            for at, count, kind, key, value in published
            if count == index
            and at == device[index - 1][0]
            and kind == "state"
            and value is not None
        }

    four = sid == "ergobq:four_motor"
    assert len(events["connect"]) == len(events[_RECONNECT]) == 2
    assert state("button:ergobq_metadata") == {
        "ergobq_product_id": "txbazdssmqcnndfd" if four else "txbazdssmqcnndfc",
        "ergobq_hardware_version": "H1",
        "ergobq_firmware_version": "2.3",
    }
    start = state("connect")
    assert start["ergobq_position_1"] == 15 and ("ergobq_position_4" in start) is four
    assert "360000060132ff001005" in device[events["connect"][1] - 1][4]
    assert start["under_bed_lights_rgb"] == [255, 0, 16] and start["light_level"] == 50
    assert [state("select:ergobq_side=" + s)["ergobq_side"] for s in ("a", "b", "ab")] == [
        "a",
        "b",
        "ab",
    ]
    assert state("massage:both", 1)["ergobq_legs_on"] is True
    for name, expected in (
        ("lease:expire", [(257, 63), (757, 58), (1257, 53), (1757, 48), (2007, 45)]),
        ("lease:stop", [(257, 43), (757, 38), (1257, 33), (1382, 32)]),
        ("fault:link_loss", [(257, 17)]),
        ("after_reconnect:head_down", [(257, 16), (757, 11), (1014, 8)]),
    ):
        assert [
            (device[index - 1][0] - rows[name]["at_ms"], state(name, i)["ergobq_position_1"])
            for i, index in enumerate(events[name])
        ] == expected
    assert state(_RECONNECT)["ergobq_position_1"] == 18

    first = {"task": 1, "enabled": True, "time": "07:30", "weekdays": []}
    second = {"task": 2, "enabled": False, "time": "06:45", "weekdays": ["sunday"]}
    for key, schedules in (
        ("schedule:custom", [first]),
        ("schedule:saved_mode", [second, first]),
        ("schedule:read", [second, first]),
        ("schedule:delete", [second]),
        (_RECONNECT, [second]),
    ):
        assert state(key)["ergobq_reported_schedules"] == schedules
        assert state(key)["ergobq_schedule_count"] == len(schedules)
    saved = state("schedule:read")
    assert (
        saved["ergobq_head_minutes"],
        saved["ergobq_head_intensity"],
        saved["ergobq_head_mode"],
    ) == (15, 3, "wave")
    assert saved["under_bed_lights_on"] is False and saved["light_level"] == 100
    assert state("program:run") == {"ergobq_diy_remaining": 300}
    assert state("program:stop") == {"ergobq_diy_remaining": 0}


@pytest.mark.parametrize("instant", (0, 1))
@pytest.mark.parametrize(("layout", "motors"), [
    ("four_motor", {1: "head", 2: "legs", 3: "motor_3", 4: "waist"}),
    ("headrest", {1: "head", 2: "legs", 3: "motor_3"}),
    ("waist", {1: "head", 2: "legs", 4: "waist"}),
    ("head_legs", {1: "head", 2: "legs"}),
])
def test_current_products_travel_and_refresh_a_missing_schedule_reply(layout, motors, instant):
    snapshot = wire_store.load(family="ergobq")
    case = snapshot["scenarios"][f"ergobq:v1_9_{layout}"]
    wire_store.require_full(case)
    info = case["info"]
    rows = dict(wire_contract.ordered(case["commands"], info["second"]["commands"] if instant else {}))
    ops, device, published = wire_contract.timeline(case, snapshot["chars"], instant)
    assert info["time_controls"] == ["clock"]

    def writes(name):
        return [op.payload.hex() for op in ops if op.command == name and op.characteristic == _TX]

    assert writes("connect") == [_EMPTY, _CLOCK[instant], _FEATURES, _QUERY]
    assert writes(_RECONNECT)[0::2] == [_EMPTY, _FEATURES]
    assert writes(_RECONNECT)[-1] == _QUERY
    assert writes("button:ergobq_metadata") == [_UPDATE_VECTORS["hardware-meta"]]
    assert writes("fault:link_loss") == [_UP]
    assert writes("after_reconnect:head_down") == [_DOWN, _STOP]
    assert writes("lease:expire") == [_DOWN, _STOP]
    assert writes("lease:stop") == [_DOWN, _STOP, _STOP]
    assert rows["lease:stop"]["before_release"] == 1
    for axis, motor in motors.items():
        assert writes(f"hold_{axis}_up") == [_UPDATE_VECTORS[f"motor-{axis}-high"], _STOP]
        assert writes(f"hold_{axis}_down") == [_UPDATE_VECTORS[f"motor-{axis}-low"], _STOP]
        for direction in ("open", "close"):
            *refresh, target = writes(f"cover:{motor}_{direction}")
            assert refresh == ([_QUERY] if axis in (1, 2) and direction == "open" else [])
            assert target.startswith(f"55aa00040008{axis:02x}020004")
    assert all(f"hold_{axis}_up" not in rows for axis in set(range(1, 5)) - motors.keys())
    assert writes("target:head_10") == ["55aa00040008010200040000000ac487"]
    assert writes("cover:head_after_number") == [_QUERY, "55aa000400080102000400000009c5c7"]
    assert [op.at_ms for op in ops if op.command == "background"] == [rows["schedule:delete"]["at_ms"] + 1007]
    assert writes("background") == [_QUERY]
    assert not any(
        kind == "notify" and ops[index - 1].command == "schedule:saved_mode"
        for _, index, kind, *_ in device
    )
    assert writes("schedule:delete") == [
        "55aa0004001c29000018010000071e000000000000000000000000000032ff001005cb95"
    ]
    late_edits = [
        at for at, index, kind, *_ in device
        if kind == "notify" and ops[index - 1].command == "schedule:delete"
    ]
    assert late_edits == [rows["schedule:delete"]["at_ms"] + delay for delay in (257, 1257)]
    recreate_at = next(
        at for at, index, kind, *_ in device if kind == "notify" and ops[index - 1].command == "schedule:recreate"
    )
    assert recreate_at < late_edits[-1]
    assert any(
        at == recreate_at and kind == "state" and key == "ergobq_reported_schedules"
        and [(row["task"], row["kind"], row["time"]) for row in value] == [
            (2, "diy", "06:45"), (1, "custom", "11:30"),
        ]
        for at, _, kind, key, value in published
    )
    assert not any(
        at == late_edits[-1] and kind == "state" and key == "ergobq_reported_schedules"
        for at, _, kind, key, _ in published
    )
    side, tap = writes("side:b_tap")
    assert side == _UPDATE_VECTORS["side-b"]
    assert tap.startswith("55aa0004000801020004")
    assert writes("program:upload") == ["55aa000400163d000004210000003c00000a210100018101a10201ff9535"]
    assert writes("schedule:timed") == writes("schedule:reuse") == [
        "55aa0004001c29000018030292152500010701000103011d010103390149127ee42a99e9",
    ]
    assert writes("schedule:delete_program") == ["55aa000400102900000c0300921525010b0100050000c414"]
    assert writes("program:fixed") == writes("program:after_expiry") == [
        "55aa000400283d000004310000003c00001c3102003c0700030218251309aabb02a4122d5a112233012c00050000cdf0",
    ]
    assert writes("program:reselect") == ["55aa000400083d000004030000000627"]
    start = rows["program:fixed"]["at_ms"]
    restart = rows["program:after_expiry"]["at_ms"]
    assert not any(start < op.at_ms < restart and op.characteristic == _TX for op in ops)
    assert [
        value for at, _, kind, key, value in published
        if start <= at < restart and kind == "state" and key == "ergobq_diy_remaining"
    ] == [2, 1, 0]
    assert any(
        kind == "diagnostic" and key == "program" and value["segments"][0]["vibration"]["intensity"] == 10
        for _, _, kind, key, value in published
    )
    refresh_reply_at = next(
        at for at, index, kind, *_ in device if kind == "notify" and ops[index - 1].command == "background"
    )
    assert any(
        item[0] == refresh_reply_at and item[2:] == ["state", "ergobq_reported_schedules", [
            {"task": 2, "enabled": False, "time": "06:45", "weekdays": ["sunday"], "kind": "diy", "mode": 11},
        ]]
        for item in published
    )
    for zone in ("head", "legs"):
        assert any(item[2:] == ["state", f"ergobq_{zone}_remaining", 0] for item in published)


async def test_wrong_stamp_ends_the_handshake_before_rtc() -> None:
    original, layout = wire_inputs.case("ergobq")
    denied = replace(original, entry_data={**original.entry_data, "ergobq_stamp": ""})
    clock = wire_snapshot.FakeClock()
    recorder = wire_snapshot.Recorder(clock)
    scenario, client = wire_snapshot.capture_client(denied, recorder, layout, family="ergobq")
    assert isinstance(client, wire_snapshot.ModelClient)
    with wire_snapshot.virtual_time(clock):
        controller = await wire_snapshot._build(scenario, client)
        outcome = await wire_snapshot._connect(controller, recorder, clock)
        assert outcome["error"] == "ConnectionError"
        assert outcome["detail"] == "ErgoBQ channel authentication rejected"
        assert recorder.device == [[507, 2, "notify", _RX, "55aa0003000100db07", 0]]
        assert [frame.hex() for _, _, _, frame in recorder.events] == ["", _EMPTY]
        client.check_model()


async def test_receiver_checks_session_crc_motor_and_sync_map() -> None:
    scenario, layout = wire_inputs.case("ergobq")
    route = Route("ergobq", None, "renamed", layout, scenario.entry_data, scenario.receiver_options)
    recipe = build(route)
    assert recipe
    bed, notify = recipe.bed, Mock()

    def write(frame: str, t: int = 0) -> None:
        bed.respond("write", _TX, bytes.fromhex(frame), t, notify)

    bed.respond("subscribe", _RX, b"", 0, notify)
    with pytest.raises(ValueError, match="auth"):
        write(_UP)
    for frame in (_AUTH, _CLOCK[0], _FEATURES, _QUERY):
        write(frame)
    with pytest.raises(ValueError, match="CRC"):
        write(_UP[:-2] + "00")
    with pytest.raises(ValueError, match="absent"):
        write("55aa000400080302000400000023c3c7")
    with pytest.raises(ValueError, match="control map"):
        write("55aa000400050a040001014c68")  # DP10 without AB
    write("55aa0004000a0a0400010109040001022d1a")  # Native map order may vary.
    with pytest.raises(ValueError, match="DP41"):
        write("55aa0004000b29000007020103062d010b8d33")  # Reserved repeat bit
    write(_UP)
    with pytest.raises(ValueError, match="without DP5"):
        bed.respond("before", "-", b"", 300, notify)
    with pytest.raises(ValueError, match="before DP5"):
        write(_QUERY, 300)
    write(_STOP, 300)
    bed.respond("before", "-", b"", 301, notify)
    bed.respond("disconnect", "-", b"", 400, notify)
    bed.respond("subscribe", _RX, b"", 401, notify)
    with pytest.raises(ValueError, match="auth"):
        write(_STOP, 402)
    layout["properties"] = {"*": ["notify", "write"], _TX: []}
    assert build(route) is None


async def test_replay_detects_stale_zone_report_in_next_partial_edit() -> None:
    snapshot = wire_store.load(family="ergobq")
    case = snapshot["scenarios"]["ergobq"]
    ops, _, _ = wire_contract.timeline(case, snapshot["chars"], 0)
    replies = {
        ops[event[1] - 1].command: event for event in case["info"]["device"] if event[2] == "notify"
    }
    before = replies["select:ergobq_head_timer=15 min"]
    later = replies["select:ergobq_head_mode=wave"]
    assert before[0] < later[0] and before[4] != later[4]
    later[4] = before[4]
    failures = await wire_snapshot.replay(snapshot, ["ergobq"], require_full=True)
    assert "command select:ergobq_head_mode=pulse write" in failures["ergobq"]
