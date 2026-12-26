"""Thrive Sleep 1.1.2 GATT, queue, alarm and current-session reply examples."""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.thrivesleep import ThriveSleep, build
from scripts.wire_contract import Timeline

_ACK = "thrivesleep:level5:w1:ack"
_TX = "d44bc439-abfd-45a2-b575-925416129600"
_RX = "d44bc439-abfd-45a2-b575-925416129601"
_GATT = {
    row["name"].removeprefix("bleServiceUUID").lower().replace("nordic", "n1"): tuple(
        row[field].lower() for field in ("service", "write", "declared_notify")
    )
    for row in json.loads((Path(__file__).parent / "fixtures/thrivesleep/gatt.json").read_text())
}
_SYNC = {
    "cool_flow": ("6e200d08030138010203041b04", "6e200d0803013807100214121e"),
    "eco_comfort": ("6e200d08030138010203041801", "6e200d08030138071002140f1b"),
    "level5": ("6e200d08030138010203041e07", "6e200d08030138071002141521"),
}
_CALENDAR = ("6e200d080301380102030406ef", "6e200d08030138071002133944")
_FRAMED = ("6e02010071", "6e08010178", "6e0a000179", "6e15010185")
_RAW = ("00", "01", "01", "01")
_UP = "6e01002493"
_STOP = "6e01006edd"
_QUERY = "6e2008050100009c"
_WEEKDAYS = "6e200d0501010100071e45f906"
_TV_ERROR = "This Thrive Sleep product does not offer that action"


@pytest.fixture(scope="module")
def thrive() -> dict:
    return wire_store.load(family="thrivesleep")


def _capture(snapshot: dict, sid: str, instant: int) -> tuple[dict, Timeline]:
    case = snapshot["scenarios"][sid]
    wire_store.require_full(case)
    info = case["info"]
    assert info["time_controls"] == ["clock", "alarm"]
    assert not info.get("interrupted_writes")
    delta = info["second"]["commands"] if instant else {}
    return dict(wire_contract.ordered(case["commands"], delta)), wire_contract.timeline(
        case, snapshot["chars"], instant, write_ms=7
    )


def _writes(rows: dict, stream: Timeline, name: str) -> list[tuple[int, str]]:
    return [
        (op.at_ms - rows[name]["at_ms"], op.payload.hex())
        for op in stream.operations
        if op.command == name and op.payload
    ]


def _report(stream: Timeline, name: str, tick: int, frame: str, *, link: int = 0) -> dict:
    ordinal, op = [
        (i, o) for i, o in enumerate(stream.operations, 1) if o.command == name and o.payload
    ][tick - 1]
    rx = [o.characteristic for o in stream.operations if o.kind == "notify"][link]
    event = [op.at_ms + 7, ordinal, "notify", rx, frame, link]
    ref = stream.device.index(event) + 1
    result = {}
    for at, index, kind, key, value in stream.published:
        if index == ref and at == event[0]:
            assert kind == ("diagnostic" if key == "observations" else "state")
            result.setdefault(key, value)
    return result


def test_route_requires_one_recognized_service_write_property_and_first_notifier() -> None:
    case, layout = wire_inputs.case("thrivesleep")
    route = Route(case.bed_type, None, "unrelated", layout, case.entry_data)
    default = build(route)
    assert default and isinstance(default.bed, ThriveSleep) and default.bed.product == "cool_flow"
    assert build(replace(route, variant="other")) is None
    assert build(replace(route, bed_type="other")) is None
    mixed = {**layout["services"], _GATT["n1"][0]: list(_GATT["n1"][1:])}
    assert build(replace(route, layout={"services": mixed})) is None
    for props in (
        {"*": []},
        {"*": ["write", "notify"], _TX: []},
        {"*": ["write"]},
        {_TX: ["write-without-response"]},
    ):
        assert build(replace(route, layout={**layout, "properties": props})) is None
    first = build(replace(route, layout={"services": layout["services"]}))
    assert first and isinstance(first.bed, ThriveSleep) and first.bed.rx == _TX


def test_startup_order_side_checksums_release_and_alarm_readback() -> None:
    case, layout = wire_inputs.case("thrivesleep:eco_comfort:w1")
    recipe = build(Route(case.bed_type, case.protocol_variant, "other", layout, case.entry_data))
    assert recipe
    bed, notify = recipe.bed, Mock()
    now = 0

    def write(frame: str, delay: int = 107) -> None:
        nonlocal now
        now += delay
        bed.respond("write", _TX, bytes.fromhex(frame), now, notify)

    with pytest.raises(ValueError, match="GATT"):
        bed.respond("subscribe", _TX, b"", 0, notify)
    bed.respond("subscribe", _RX, b"", 0, notify)
    with pytest.raises(ValueError, match="startup"):
        write(_FRAMED[1])
    write(_FRAMED[0])
    with pytest.raises(ValueError, match="Early"):
        write(_FRAMED[1])
    write(_FRAMED[1], 1007)
    write(_FRAMED[2])
    write(_FRAMED[3])
    write(_CALENDAR[0])
    with pytest.raises(ValueError, match="frame"):
        write("6e01002494")
    with pytest.raises(ValueError, match="side"):
        write("6e01012494")
    with pytest.raises(ValueError, match="Unavailable"):
        write("6e010058c7")
    with pytest.raises(ValueError, match="RGB"):
        write("6e0cff017a6e0d020381")
    write(_UP)
    with pytest.raises(ValueError, match="Missing Thrive Sleep STOP"):
        bed.respond("before", "-", b"", now, notify)
    with pytest.raises(ValueError, match="changed"):
        write("6e01002594")
    write(_STOP)
    bed.respond("before", "-", b"", now, notify)
    write(_WEEKDAYS)
    write(_QUERY)
    notify.assert_called_with(_RX, bytes.fromhex("6e200d0501020100071e45f907"))
    write("6e2008050201019f")
    notify.reset_mock()
    write(_QUERY)
    notify.assert_not_called()
    assert bed.intended("preset_tv", "ValueError", _TV_ERROR, declared=False)
    assert not bed.intended("preset_tv", "ValueError", _TV_ERROR, declared=True)
    assert not bed.intended("preset_tv", "ValueError", "other", declared=False)
    assert not bed.intended("preset_zero_g", "ValueError", _TV_ERROR, declared=False)


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize(
    ("sid", "product", "route"),
    [
        ("thrivesleep", "cool_flow", "w1"),
        (_ACK, "level5", "w1"),
        *(
            (f"thrivesleep:{product}:{route}", product, route)
            for product in _SYNC
            for route in _GATT
        ),
    ],
)
def test_startup_and_renewed_motion_on_every_link(
    thrive: dict, instant: int, sid: str, product: str, route: str
) -> None:
    rows, stream = _capture(thrive, sid, instant)
    service, tx, nominal = _GATT[route]
    ack = sid == _ACK
    rx = tx if ack else nominal
    assert thrive["scenarios"][sid]["info"]["setup"]["gatt"]["services"] == [
        [service, [tx, nominal]]
    ]
    for op in stream.operations:
        if op.payload:
            assert op.characteristic == tx and op.kind is ack
        else:
            assert op.characteristic == rx and op.kind in ("notify", "unnotify")
    assert stream.operations[0] == (0, "connect", rx, "notify", b"")
    assert stream.operations[-1].kind == "unnotify"
    raw = route == "n1"
    startup = list(zip((0, 1007, 1114, 1221), _RAW if raw else _FRAMED, strict=True))
    startup.append((1328, _CALENDAR[instant]))
    if product == "level5":
        startup.append((1435, "6e2008060300009f"))
    assert _writes(rows, stream, "connect") == startup
    assert _report(stream, "connect", 2, "6e09010078")["observations"] == {"clock": True}
    assert _report(stream, "connect", 3, "6e0e00037f")["observations"] == {
        "clock": True,
        "light": True,
    }
    assert _writes(rows, stream, "sync_clock") == [(100, _SYNC[product][instant])]
    up, stop = ("24", "6e") if raw else (_UP, _STOP)
    assert _writes(rows, stream, "stop:back_open") == [
        (100, up),
        (207, up),
        (314, stop),
        (421, stop),
    ]
    for name, count, end, release, samples in (
        ("lease:expire", 18, 2000, 2026, (("6e90392d64", 45), ("6e90393168", 49))),
        ("lease:stop", 12, 1375, 1384, (("6e90393f76", 63), ("6e9039437a", 67))),
    ):
        row = rows[name]
        assert row["call"]["renew_after_ms"] == 800
        assert (row["before_release"], row["ended_ms"]) == (count, end)
        assert _writes(rows, stream, name) == [
            *((100 + i * 107, up) for i in range(count)),
            (release, stop),
        ]
        for tick, (frame, angle) in zip((1, 5), samples, strict=True):
            observation = _report(stream, name, tick, frame)["observations"]
            assert (observation["no"], observation["status"], observation["angle"]) == (2, 1, angle)
    tv = _writes(rows, stream, "preset_tv")
    if product == "eco_comfort":
        assert not tv and rows["preset_tv"]["detail"] == _TV_ERROR
    else:
        assert tv == [(100, "58" if raw else "6e010058c7")]


@pytest.mark.parametrize("instant", [0, 1])
def test_query_update_delete_and_product_specific_controls(thrive: dict, instant: int) -> None:
    for sid in ("thrivesleep", "thrivesleep:eco_comfort:n1", "thrivesleep:level5:w1"):
        rows, stream = _capture(thrive, sid, instant)
        query = "button:thrivesleep_query_alarms"
        assert _writes(rows, stream, query) == [(100, _QUERY)]
        previous = _report(stream, query, 1, "6e200d0501020100060f460100")["thrivesleep_alarms"]
        assert previous == [
            {"id": 1, "reserved": 0, "hour": 6, "minute": 15, "mode": 70, "repeatCode": 1}
        ]
        alarm = rows["repeat_alarm"]["call"]["args"][0]["alarm"]
        assert alarm["enabled"] is True and alarm["weekdays"] == list(range(5))
        assert (alarm["hour"], alarm["minute"], alarm["wake_action"]) == (7, 30, "zero_g")
        assert _writes(rows, stream, "repeat_alarm") == [(100, _WEEKDAYS)]
        updated = _report(stream, "repeat_alarm", 1, "6e200d0501030100071e45f908")
        assert updated["thrivesleep_alarms"] == [
            {"id": 1, "reserved": 0, "hour": 7, "minute": 30, "mode": 69, "repeatCode": 249}
        ]
        assert _writes(rows, stream, "delete_alarm") == [(100, "6e2008050201019f")]
        deleted = rows["delete_alarm"]["at_ms"] + 107
        assert any(
            at == deleted and key == "thrivesleep_alarms" and value == []
            for at, _, _, key, value in stream.published
        )
        assert _writes(rows, stream, "light_rgb") == [(100, "6e0cff017a6e0d020380")]
        if sid == "thrivesleep":
            assert _writes(rows, stream, "button:thrivesleep_fan_timer5_hour") == [
                (100, "6e0100a817")
            ]
        elif ":eco_comfort:" in sid:
            assert _writes(rows, stream, "button:thrivesleep_therapy_warm") == [
                (100, "6e200b04010100ff8c143e")
            ]
            assert _writes(rows, stream, "select:thrivesleep_noise_sound=pink") == [
                (100, "6e200a090401000202aa")
            ]
        else:
            assert _writes(rows, stream, "button:thrivesleep_music_pause_play") == [
                (100, "6e0100d746")
            ]


@pytest.mark.parametrize("instant", [0, 1])
def test_level5_returned_name_and_music_reports_gate_the_current_session(
    thrive: dict, instant: int
) -> None:
    rows, stream = _capture(thrive, _ACK, instant)
    assert _report(stream, "connect", 4, "6e90b000ae")["thrivesleep_music_bluetooth"] is False
    name = _report(stream, "connect", 6, "6e200d060302004245442d31cf")
    assert name["observations"]["sleepAdvName"] == "BED-1"
    assert _writes(rows, stream, "read_positions") == [(100, "6e2008060100009d")]
    assert (
        _report(stream, "read_positions", 1, "6e20090601020001a1")["thrivesleep_anti_snore"] is True
    )
    for key, request, reply, value in (
        ("anti_snore", "6e20090601010001a0", "6e20090601020001a1", True),
        ("anti_snore", "6e200906010100009f", "6e20090601020000a0", False),
        ("music_bluetooth", "6e0100d847", "6e20090903020001a6", True),
        ("music_bluetooth", "6e0100d847", "6e20090903020000a5", False),
    ):
        command = f"switch:thrivesleep_{key}={'on' if value else 'off'}"
        assert _writes(rows, stream, command) == [(100, request)]
        assert _report(stream, command, 1, reply)["thrivesleep_" + key] is value
    assert _writes(rows, stream, "light:five_minutes") == [(0, "6e0b012ca6")]
    assert _writes(rows, stream, "light:red") == [(100, "6e0cffff786e0d00007b")]
    assert _writes(rows, stream, "alarm:once") == [(100, "6e200d050101070000004601f0")]
    assert _writes(rows, stream, "alarm:disabled") == [(100, "6e200d0501010200173b45fe39")]
    fault = rows["fault:link_loss"]
    assert _writes(rows, stream, "fault:link_loss") == [(100, _UP)]
    assert _report(stream, "fault:link_loss", 1, "6e90394b82")["observations"]["angle"] == 75
    assert [
        fault["at_ms"] + 150,
        "before:fault:link_loss",
        "disconnect",
        "-",
        "",
        "link_loss",
    ] in stream.device
    assert fault["error"] == "ConnectionError" and fault["elapsed_ms"] == 200
    reconnect = "reconnect:fault:link_loss"
    assert rows[reconnect]["handles"] == [[258, _TX], [259, _RX]]
    calendar = ("6e200d08030138010203043a23", "6e200d0803013807100214313d")[instant]
    assert _writes(rows, stream, reconnect) == [
        *_writes(rows, stream, "connect")[:4],
        (1328, calendar),
        (1435, "6e2008060300009f"),
    ]
    assert _report(stream, reconnect, 2, "6e09", link=1) == {"observations": {}}
    assert _report(stream, reconnect, 2, "010078", link=1)["observations"] == {"clock": True}
    empty = _report(stream, reconnect, 6, "6e200806030200a1", link=1)
    assert empty["observations"]["sleepAdvName"] == "" and empty["thrivesleep_anti_snore"] is None
    assert rows["reconnected:snore"]["error"] == "ValueError" and not _writes(
        rows, stream, "reconnected:snore"
    )
    assert _writes(rows, stream, "reconnected:alarms") == [(100, _QUERY)]
    alarms = _report(stream, "reconnected:alarms", 1, "6e200d0501020200173b45fe3a", link=1)
    assert alarms["thrivesleep_alarms"] == [
        {"id": 7, "reserved": 0, "hour": 0, "minute": 0, "mode": 70, "repeatCode": 1},
        {"id": 2, "reserved": 0, "hour": 23, "minute": 59, "mode": 69, "repeatCode": 254},
    ]
    assert _writes(rows, stream, "reconnected:down") == [
        *((100 + 107 * i, "6e01002594") for i in range(9)),
        (1063, _STOP),
    ]


def test_file_replay_rejects_a_valid_but_stale_moving_sample() -> None:
    snapshot = wire_store.load(family="thrivesleep")
    sid = "thrivesleep:level5:n1"
    with asyncio.Runner(debug=False) as runner:
        assert not runner.run(wire_snapshot.replay(snapshot, [sid], require_full=True))
        events = snapshot["scenarios"][sid]["info"]["device"]
        earlier = next(e for e in events if e[4] == "6e90392d64")
        later = next(e for e in events if e[4] == "6e90393168")
        assert earlier[0] < later[0]
        later[4] = earlier[4]
        failures = runner.run(wire_snapshot.replay(snapshot, [sid], require_full=True))
    assert "published" in failures[sid] and "angle" in failures[sid]
