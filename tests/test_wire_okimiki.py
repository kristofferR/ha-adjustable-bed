"""Okimiki 1.0.1 controls, corrected capability and alarm events, and link recovery."""

import asyncio
from dataclasses import replace
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.okimiki import Okimiki, build

_TX = "d44bc439-abfd-45a2-b575-925416129600"
_RX = "d44bc439-abfd-45a2-b575-925416129601"
_N_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_N_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_SAVED = "okimiki:KWRN:w1"
_SINGLE = "okimiki:IQRM:nordic"
_REPEAT = "okimiki:KWRN:nordic"
_MINIMAL = "okimiki:IPRM:nordic"
_ROUTES = ("okimiki", "okimiki:HCRN:nordic", _MINIMAL, _SINGLE, _REPEAT, _SAVED)
_QUERY = "6e2008050100009c"
_START_CLOCK = (
    ("6e200c080201695735a5003f", "6e200d080301380102030405ee"),
    ("6e200c0802016a57eef00549", "6e200d08030138071002133843"),
)


def test_gatt_selection_and_product_scope() -> None:
    _, layout = wire_inputs.case("okimiki")
    route = Route("okimiki", "HCRN", "probe", layout, {})
    assert build(replace(route, variant="unknown")) is None
    assert build(replace(route, layout={**layout, "services": {"other": [_TX, _RX]}})) is None
    layout["properties"][_TX] = ["write-without-response"]
    assert build(route) is None
    layout["properties"][_TX] = ["write"]
    layout["properties"][_RX] = ["indicate"]
    assert build(route) is None
    layout["properties"][_TX] = ["write", "notify"]
    recipe = build(route)
    assert recipe and isinstance(recipe.bed, Okimiki)
    assert recipe.bed.tx == recipe.bed.rx == _TX


@pytest.mark.parametrize("properties", [None, {"*": ["notify"], _TX.upper(): ["write"]}])
async def test_inherited_roles_keep_startup_replies(properties: dict | None) -> None:
    scenario, layout = wire_inputs.case("okimiki")
    [service] = layout["services"]
    layout["services"][service] = [_TX.upper(), _RX.upper()]
    if properties is None:
        del layout["properties"]
    else:
        layout["properties"] = properties
    case = await wire_snapshot.capture_scenario(scenario, layout, family="okimiki")
    assert case["receiver"] == "model"
    rx = _TX if properties is None else _RX
    assert [row[3:5] for row in case["device"][:2]] == [[rx, "6e09010078"], [rx, "6e0e00037f"]]
    assert "light:rgb" in case["commands"]


def test_receiver_requires_setup_order_countdown_pair_and_release() -> None:
    bed = Okimiki("IQRM", _TX, _RX, nordic=False, light=True, saved=False)
    notify = Mock()

    def send(packet: str) -> None:
        bed.respond("write", _TX, bytes.fromhex(packet), 0, notify)

    with pytest.raises(ValueError, match="Unexpected"):
        send("6e0100006f")
    bed.respond("subscribe", _RX, b"", 0, notify)
    send("6e0100006f")
    with pytest.raises(ValueError, match="epoch/zone"):
        send(_START_CLOCK[0][1])
    for frame in (*_START_CLOCK[0], "6e08010178", "6e0a000179"):
        send(frame)
    for frame in ("24", "6e01012494", "6e01002492", _QUERY, "6e060159ce"):
        with pytest.raises(ValueError):
            send(frame)
    send("6e052c009f")
    with pytest.raises(ValueError, match="frame pair"):
        bed.respond("before", "-", b"", 0, notify)
    with pytest.raises(ValueError, match="high byte"):
        send("6e01002493")
    send("6e060159ce")
    notify.assert_called_with(_RX, bytes.fromhex("6e07010177"))
    for key in ("6e01002493", "6e010031a0"):
        send(key)
        with pytest.raises(ValueError, match="release"):
            bed.respond("before", "-", b"", 0, notify)
        with pytest.raises(ValueError, match="release"):
            send("6e01002594")
        send("6e01006edd")
        bed.respond("before", "-", b"", 0, notify)
    assert (
        bed.intended(
            "fault:link_loss", "ConnectionError", "Okimiki session changed", declared=True
        )
        is None
    )
    assert (
        bed.intended("sync_clock", "ValueError", "This product has no clock", declared=False)
        is None
    )


class _Capture:
    def __init__(self, sid: str, instant: int) -> None:
        data = wire_store.load(family="okimiki")
        case = data["scenarios"][sid]
        self.info = case["info"]
        delta = self.info["second"]["commands"] if instant else {}
        self.rows = dict(wire_contract.ordered(case["commands"], delta))
        self.stream = wire_contract.timeline(case, data["chars"], instant, write_ms=7)
        tx, rx = (_N_TX, _N_RX) if sid.endswith(":nordic") else (_TX, _RX)
        assert all(
            op.characteristic == rx
            if op.kind == "notify"
            else op.characteristic == tx and op.kind is (sid == _SAVED)
            for op in self.stream.operations
        )
        assert all(row[3] == rx for row in self.stream.device if row[2] == "notify")

    def writes(self, command: str) -> list[tuple[int, str]]:
        return [
            (op.at_ms - self.rows[command]["at_ms"], op.payload.hex())
            for op in self.stream.operations
            if op.command == command
        ]

    def denied(self, command: str) -> None:
        row = self.rows[command]
        assert row["error"] == "ValueError" and row["intended"] and not self.writes(command)

    def reply(self, n: int, command: str, sent: str, received: str, event: str) -> dict:
        at, trigger, kind, _, frame, _ = self.stream.device[n - 1]
        op = self.stream.operations[trigger - 1]
        assert (op.command, op.payload.hex(), at - op.at_ms) == (command, sent, 7)
        assert (kind, frame) == ("notify", received)
        # A following list request clears the local cache at the same tick.
        values = {}
        for t, i, channel, key, value in self.stream.published:
            if (t, i) == (at, n):
                values[key] = value
                if (channel, key) == ("diagnostic", "last_event"):
                    break
        assert values["last_event"] == event
        return values


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("sid", _ROUTES)
def test_setup_queries_gate_clock_alarm_and_light(sid: str, instant: int) -> None:
    c = _Capture(sid, instant)
    nordic = sid.endswith(":nordic")
    alarm, light = ("01", "01") if nordic else ("6e08010178", "6e0a000179")
    setup = [(0, ""), (0, "00" if nordic else "6e0100006f")]
    has_clock = sid in (_SINGLE, _REPEAT, _SAVED)
    assert c.info["time_controls"] == (["clock", "alarm"] if has_clock else [])
    if has_clock:
        epoch, calendar = _START_CLOCK[instant]
        setup += [(100, epoch), (200, calendar)]
        sync = (
            (
                ("6e200c080201695735d1006b", "6e200d0803013801020304311a"),
                ("6e200c0802016a57ef1c0576", "6e200d08030138071002142834"),
            )
            if nordic
            else (
                ("6e200c080201695735d0006a", "6e200d08030138010203043019"),
                ("6e200c0802016a57ef1b0575", "6e200d08030138071002142733"),
            )
        )[instant]
        assert c.writes("sync_clock") == [(93, sync[0]), (193, sync[1])]
    else:
        c.denied("sync_clock")
    probe = 507 if has_clock else 307
    assert c.writes("connect") == setup + [(probe, alarm), (probe + 307, light)]
    assert c.stream.device[0][0] == probe + 7
    menus = ["alarm"] if has_clock else []
    assert c.reply(1, "connect", alarm, "6e09010078", "alarm")["menus"] == menus
    if sid == _SAVED:
        for command in ("lights_on", "lights_off", "light_color"):
            c.denied(command)
        return
    assert c.stream.device[1][0] == probe + 314
    assert c.reply(2, "connect", light, "6e0e00037f", "light")["menus"] == [*menus, "light"]
    assert c.writes("lights_on") == [(200, "6e0bffff77")]
    assert c.writes("lights_off") == [(93, "75" if nordic else "6e010075e4")]
    assert c.writes("light_color") == [(93, "6e0cffff786e0d8000fb")]
    timers = [("number:okimiki_light_seconds=900", "6e0b038400", 900)]
    if sid == "okimiki":
        assert c.writes("light:rgb") == [(93, "6e0cff017a6e0d020380")]
        timers.append(("light:300s", "6e0b012ca6", 300))
    for command, frame, value in timers:
        assert c.writes(command) == [(200, frame)]
        assert [
            c.rows[command]["at_ms"] + 207,
            2,
            "state",
            "okimiki_light_seconds",
            value,
        ] in c.stream.published


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("sid", _ROUTES)
def test_raw_or_framed_gestures_and_renewed_motion(sid: str, instant: int) -> None:
    c = _Capture(sid, instant)
    nordic = sid.endswith(":nordic")
    release, all_off = ("6e", "47") if nordic else ("6e01006edd", "6e010047b6")
    if sid == "okimiki":
        assert c.rows["tap:before_first_tick"]["status"] == "no_writes"
    assert c.rows["button:okimiki_release"]["status"] == "no_writes"
    assert c.writes("preset_flat") == [(93, "31" if nordic else "6e010031a0"), (193, release)]
    for key, raw, framed in (
        ("head_up", "24", "6e01002493"),
        ("head_down", "25", "6e01002594"),
        ("foot_up", "26", "6e01002695"),
        ("foot_down", "27", "6e01002796"),
        ("head_foot_up", "29", "6e01002998"),
        ("head_foot_down", "2a", "6e01002a99"),
    ):
        assert c.writes(f"hold_okimiki_{key}") == [
            (101 + i * 100, raw if nordic else framed) for i in range(9)
        ] + [(1001, release)]
    for name, end, count, stops in (
        ("lease:expire", 2000, 19, [(2001, release)]),
        ("lease:stop", 1375, 13, [(1401, release), (1501, all_off), (1608, release)]),
    ):
        row = c.rows[name]
        assert (row["call"]["duration_ms"], row["call"]["renew_after_ms"]) == (1200, 800)
        assert (row["ended_ms"], row["before_release"]) == (end, count)
        assert c.writes(name) == [
            (101 + i * 100, "24" if nordic else "6e01002493") for i in range(count)
        ] + stops
    if sid == _MINIMAL:
        for name in ("preset_lounge", "preset_zero_g", "memory_recall_1", "memory_program_1"):
            c.denied(name)
        return
    for name, delay, raw, framed in (
        ("preset_lounge", 93, "59", "6e010059c8"),
        ("preset_zero_g", 93, "45", "6e010045b4"),
        ("memory_recall_1", 93, "2e", "6e01002e9d"),
        ("memory_recall_2", 93, "2f", "6e01002f9e"),
        ("memory_program_1", 3000, "2b", "6e01002b9a"),
        ("memory_program_2", 3000, "2c", "6e01002c9b"),
        ("button:okimiki_save_lounge", 3000, "65", "6e010065d4"),
        ("button:okimiki_save_zero_gravity", 3000, "66", "6e010066d5"),
    ):
        ((at, frame),) = c.writes(name)
        # The recording rounds a tick to the millisecond.
        assert abs(at - delay) <= 1 and frame == (raw if nordic else framed)


@pytest.mark.parametrize("instant", [0, 1])
def test_iqrm_local_countdown_and_cancel_acknowledgements(instant: int) -> None:
    c = _Capture(_SINGLE, instant)
    call = c.rows["alarm:single"]["call"]
    assert call["service"] == "okimiki.request" and call["data"]["local_time"] == [8, 5]
    assert wire_contract._time_control(call) == "alarm"
    data = dict(call["data"])
    del data["enabled"]
    assert wire_contract._time_control({**call, "data": data}) == "alarm"
    data["local_time"] = [8, 60]
    assert wire_contract._time_control({**call, "data": data}) is None
    assert wire_contract._time_control(c.rows["alarm:cancel"]["call"]) is None
    # 08:05 is 300 or 344 minutes away at the two local instants.
    assert c.writes("alarm:single") == [
        (0, ("6e052c009f", "6e055800cb")[instant]),
        (100, "6e060159ce"),
    ]
    assert c.writes("alarm:cancel") == [(93, "6e05000073"), (193, "6e06000074")]
    c.reply(3, "alarm:single", "6e060159ce", "6e07010177", "alarm_add_success")
    c.reply(4, "alarm:cancel", "6e06000074", "6e07010278", "alarm_cancel_success")


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("sid", [_REPEAT, _SAVED])
def test_kwrn_saved_record_survives_edit_disconnect_and_reload_until_delete(
    sid: str, instant: int
) -> None:
    c = _Capture(sid, instant)
    call = c.rows["alarm:repeat"]["call"]
    assert call["service"] == "okimiki.request" and call["data"]["local_time"] == [7, 30]
    assert wire_contract._time_control(call) == "alarm"
    assert wire_contract._time_control({**call, "data": {**call["data"], "enabled": False}}) is None
    assert wire_contract._time_control(c.rows["alarm:disable"]["call"]) is None

    def record(n: int, name: str, sent: str, reply: str, *, enabled: bool) -> None:
        event = "alarm_list" if sent == _QUERY else "alarm_update"
        state = c.reply(n, name, sent, reply, event)
        assert state["okimiki_alarm_count"] == 1
        assert state["okimiki_alarm_records"] == [
            {
                "enabled": enabled,
                "slot": 1,
                "time": "07:30",
                "wake_action": "lounge",
                "weekdays": ["monday", "friday"],
            }
        ]

    if sid == _REPEAT:
        assert c.writes("alarm:repeat") == [(0, "6e200d0501010100071e5989aa")]
        record(3, "alarm:list", _QUERY, "6e200d0501020100071e5989ab", enabled=True)
        record(
            4,
            "alarm:disable",
            "6e200d0501010100071e5988a9",
            "6e200d0501030100071e5988ab",
            enabled=False,
        )
    else:
        initial = c.reply(2, "alarm:initial", _QUERY, "6e200d05010201a5062d4503c4", "alarm_list")
        assert initial["okimiki_alarm_records"] == [
            {
                "enabled": True,
                "slot": 1,
                "time": "06:45",
                "wake_action": "zero_gravity",
                "weekdays": ["sunday"],
            }
        ]
        edit = "6e200d05010101a5071e59894f"
        assert c.writes("alarm:repeat") == [(93, edit)]
        record(3, "alarm:repeat", edit, "6e200d05010301a5071e598951", enabled=True)
        record(4, "alarm:list", _QUERY, "6e200d05010201a5071e598950", enabled=True)
        record(
            5,
            "alarm:disable",
            "6e200d05010101a5071e59884e",
            "6e200d05010301a5071e598850",
            enabled=False,
        )
        fault = c.rows["fault:link_loss"]
        assert fault["error"] == "ConnectionError" and fault["intended"]
        assert fault["detail"] == "Okimiki session changed"
        assert c.writes("fault:link_loss") == [(101, "6e01002493")]
        assert c.stream.device[5] == [
            fault["at_ms"] + 150,
            "before:fault:link_loss",
            "disconnect",
            "-",
            "",
            "link_loss",
        ]
        reconnect = "reconnect:fault:link_loss"
        assert c.rows[reconnect]["at_ms"] == fault["at_ms"] + 201
        assert c.rows[reconnect]["handles"] == [[258, _TX], [259, _RX]]
        epoch, calendar = (
            ("6e200c080201695735d90073", "6e200d08030138010203043922"),
            ("6e200c0802016a57ef24057e", "6e200d0803013807100214303c"),
        )[instant]
        assert c.writes(reconnect) == [
            (0, ""),
            (0, "6e0100006f"),
            (100, epoch),
            (200, calendar),
            (507, "6e08010178"),
            (814, "6e0a000179"),
        ]
        assert c.stream.device[6][-1] == 1
        assert (
            c.reply(7, reconnect, "6e08010178", "6e09010078", "alarm")["okimiki_alarm_records"]
            == []
        )
        c.denied("alarm:stale")
        assert c.rows["alarm:stale"]["call"] == c.rows["alarm:enable"]["call"]
        record(8, "alarm:reloaded", _QUERY, "6e200d05010201a5071e59884f", enabled=False)
        record(9, "alarm:enable", edit, "6e200d05010301a5071e598951", enabled=True)
    assert c.writes("alarm:list") == [(93, _QUERY)]
    assert c.writes("alarm:delete") == [(93, "6e2008050201019f")]
    assert c.writes("alarm:empty") == [(93, _QUERY)]
    n = 4 if sid == _REPEAT else 9
    assert len(c.stream.device) == n
    at = c.rows["alarm:empty"]["at_ms"] + 100
    assert c.stream.published[-2:] == [
        [at, n, "state", "okimiki_alarm_count", 0],
        [at, n, "state", "okimiki_alarm_records", []],
    ]


def test_replay_uses_reserved_byte_from_initial_alarm() -> None:
    data = wire_store.load(family="okimiki")
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire_snapshot.replay(data, [_SAVED], require_full=True)) == {}
        # Another valid slot-one reply, this time with reserved byte 00 instead of a5.
        data["scenarios"][_SAVED]["info"]["device"][1][4] = "6e200d0501020100071e5989ab"
        failures = runner.run(wire_snapshot.replay(data, [_SAVED], require_full=True))
    assert "command alarm:repeat write" in failures[_SAVED]
