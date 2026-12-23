"""Morpheus Bed 1.0.0, selector 0 and the single and two-record examples."""

from collections import defaultdict
from dataclasses import replace

import pytest

from scripts import wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.morpheus import build
from scripts.wire_contract import Timeline, ordered, timeline

_SERVICE = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_UP = "05020000000100"
_STOP = "05020000000000"
_RECONNECT = "reconnect:fault:link_loss"
_TWO = "morpheus:two_records"
_SINGLE = "a50c0e010403071e000100000000000000"
_PAIRED = "a50c0e010403071e0001020403071e0001"


def _reports(stream: Timeline) -> dict[str, list[tuple[str, dict[str, object]]]]:
    reports = defaultdict(list)
    subscription = 0
    for index, (at, trigger, kind, uuid, payload, handle) in enumerate(stream.device, 1):
        if kind == "disconnect":
            subscription += 1
            continue
        op = stream.operations[trigger - 1]
        assert (at, kind, uuid, handle) == (op.at_ms + 7, "notify", _RX, subscription)
        assert op.payload.hex() == {"a50b0e": "00b0", "a50c0e": "00c0"}[payload[:6]]
        state = {
            key: v for t, i, k, key, v in stream.published if (t, i, k) == (at, index, "state")
        }
        assert len(state) == 4
        reports[op.command].append((payload, state))
    return reports


@pytest.mark.parametrize("instant", (0, 1))
@pytest.mark.parametrize("sid", ("morpheus", _TWO))
def test_selector_clock_holds_and_reports(sid: str, instant: int) -> None:
    fixture = wire_store.load(family="morpheus")
    case = fixture["scenarios"][sid]
    info = case["info"]
    assert info["receiver"] == "model" and not info.get("gaps")
    assert info["time_controls"] == ["clock", "alarm"]
    rows = dict(ordered(case["commands"], info["second"]["commands"] if instant else {}))
    stream = timeline(case, fixture["chars"], instant)
    assert info["setup"]["gatt"]["services"] == [[_SERVICE, [_TX, _RX]]]
    writes: dict[str, list[tuple[int, str]]] = defaultdict(list)
    subscribed = []
    for op in stream.operations:
        if op.kind == "notify":
            assert op.characteristic == _RX
            subscribed.append(op.command)
        else:
            assert op.kind is False and op.characteristic == _TX
            writes[op.command].append((op.at_ms - rows[op.command]["at_ms"], op.payload.hex()))
    assert subscribed == ["connect", _RECONNECT]
    assert not any(event[2] == "position" for event in stream.published)
    reports = _reports(stream)

    # Weekday, day, time, year, month. The July instant is already Thursday locally.
    for name, first, second in (
        ("connect", "07041a010205030405", "07041a071004021338"),
        (_RECONNECT, "07041a01020503051b", "07041a071004021512"),
    ):
        assert writes[name] == [(0, (first, second)[instant]), (200, "00b0"), (500, "00b0")]
    sync = ("07041a010205030415", "07041a07100402140c")[instant]
    assert writes["sync_clock"] == [(0, sync), (500, sync)]
    assert writes["lights_toggle"] == [(0, "05020002000000"), (107, _STOP)]
    for name, frame in (
        ("memory_program_1", "05020001000000"),
        ("button:morpheus_reset_memory", "05020800100000"),
    ):
        assert writes[name] == [(t, frame) for t in range(0, 6300, 300)] + [(6400, _STOP)]
    for name, count, end in (("lease:expire", 7, 2000), ("lease:stop", 5, 1375)):
        call = rows[name]["call"]
        assert (call["mode"], call["duration_ms"], call["renew_after_ms"]) == ("stream", 1200, 800)
        assert (rows[name]["before_release"], rows[name]["ended_ms"]) == (count, end)
        assert writes[name] == [(300 * i, _UP) for i in range(count)] + [(end + 100, _STOP)]
    lost = rows["fault:link_loss"]
    assert lost["intended"] and (lost["error"], lost["elapsed_ms"]) == ("BedNotConnectedError", 600)
    assert writes["fault:link_loss"] == [(0, _UP), (300, _UP)]
    assert [
        lost["at_ms"] + 450,
        "before:fault:link_loss",
        "disconnect",
        "-",
        "",
        "link_loss",
    ] in stream.device

    # Both sides follow every control, so two-record reports repeat the same values.
    if sid == _TWO:
        start = "a50b0e0204b1050300000104b105030000"
        timer, strength, mode = 30, 5, 2
    else:
        start = "a50b0e0102580406000000000000000000"
        timer, strength, mode = 10, 4, 3
    initial = {
        "massage_active": True,
        "massage_timer": timer,
        "massage_intensity": strength,
        "massage_mode": mode,
    }
    assert reports["connect"] == [(start, initial)] * 2
    for name, key, single, paired, minutes, delta, new_mode in (
        ("massage_toggle", "05020000010000", "00000406", "00000503", 0, 0, mode),
        ("massage_intensity_down", "05020180000000", "00000306", "00000403", 0, -1, mode),
        ("massage_intensity_up", "050200000c0000", "00000406", "00000503", 0, 0, mode),
        ("button:morpheus_massage_timer", "05020000020000", "02580406", "02580503", 10, 0, mode),
        (
            "button:morpheus_massage_mode_next",
            "05021000000000",
            "02580401",
            "02580506",
            10,
            0,
            3 if sid == _TWO else 1,
        ),
        (
            "button:morpheus_massage_mode_previous",
            "05020400000000",
            "02580406",
            "02580503",
            10,
            0,
            mode,
        ),
    ):
        assert writes[name] == [(0, key), (300, "00b0"), (600, "00b0"), (900, "00b0")]
        report = (
            f"a50b0e02{paired}000001{paired}0000"
            if sid == _TWO
            else f"a50b0e01{single}000000000000000000"
        )
        state = {
            "massage_active": bool(minutes),
            "massage_timer": minutes,
            "massage_intensity": strength + delta,
            "massage_mode": new_mode,
        }
        assert reports[name] == [(report, state)] * 3
    assert reports[_RECONNECT] == reports["button:morpheus_refresh_massage"] * 2

    # Alarm ID 1 comes first. Disable preserves its freshly queried time and wake code.

    def alarm(fields: str) -> str:
        return f"a50c0e01{fields}" + (f"02{fields}" if sid == _TWO else "00" * 7)

    before = {
        "alarm_enabled": True,
        "alarm_time": "07:30",
        "alarm_weekdays": [],
        "alarm_wake_action": "tv",
    }
    assert reports["button:morpheus_refresh_alarm"] == [
        (_PAIRED if sid == _TWO else _SINGLE, before)
    ]
    setting = "0705be01071e000100"
    disable = "0705be01071e000000"
    queries = [(500, "00c0"), (600, "00c0"), (700, "00c0")]
    assert writes["set_alarm:True"] == [(0, setting), (300, setting), *queries]
    assert writes["set_alarm:False"] == [
        (0, "00c0"),
        (7, disable),
        (307, disable),
        (507, "00c0"),
        (607, "00c0"),
        (707, "00c0"),
    ]
    enabled = {
        "alarm_enabled": True,
        "alarm_time": "07:30",
        "alarm_weekdays": ["monday", "tuesday", "wednesday", "thursday", "friday"],
        "alarm_wake_action": "zero_g",
    }
    active = (alarm("be01071e0001"), enabled)
    disabled = (
        alarm("be01071e0000"),
        {**enabled, "alarm_enabled": False, "alarm_time": None},
    )
    assert reports["set_alarm:True"] == [active] * 3
    assert reports["set_alarm:False"] == [active] + [disabled] * 3
    week = ("40", "10")[instant]
    once = f"0705{week}020300000100"
    assert writes["alarm:once"] == [(0, once), (300, once), *queries]
    saved = {**before, "alarm_time": "03:00", "alarm_wake_action": "reading"}
    assert reports["after_reconnect:alarm"] == [(alarm(f"{week}0203000001"), saved)]
    assert reports["alarm:once"] == reports["after_reconnect:alarm"] * 3


@pytest.mark.parametrize("sid", ("morpheus", _TWO))
async def test_replay_stale_alarm_before_disable_changes_the_actual_write(sid: str) -> None:
    fixture = wire_store.load(family="morpheus")
    assert await wire_snapshot.replay(fixture, [sid], require_full=True) == {}
    case = fixture["scenarios"][sid]
    at = case["commands"]["set_alarm:False"]["at_ms"]
    prior = next(row for row in case["info"]["device"] if row[0] == at + 7)
    assert prior[4].startswith("a50c0e01be01071e0001")
    prior[4] = _PAIRED if sid == _TWO else _SINGLE
    errors = await wire_snapshot.replay(fixture, [sid], require_full=True)
    assert "command set_alarm:False write 1" in errors[sid]


def test_receiver_refuses_wrong_selector_unconfirmed_route_and_missing_stop() -> None:
    layout = {
        "services": {_SERVICE: [_TX, _RX]},
        "properties": {_TX: ["write-without-response"], _RX: ["indicate"]},
    }
    route = Route("morpheus", None, "label", layout, {"morpheus_receiver": "AA:BB:CC:DD:EE:FF"})
    assert build(replace(route, entry_data={})) is None
    assert build(replace(route, layout={**layout, "properties": {_TX: ["write"]}})) is None
    assert build(replace(route, variant="selector_2")) is None
    recipe = build(route)
    assert recipe
    receive = recipe.bed.respond
    replies: list[tuple[str, bytes]] = []

    def notify(uuid: str, data: bytes) -> None:
        replies.append((uuid, data))

    def write(frame: str) -> None:
        receive("write", _TX, bytes.fromhex(frame), 0, notify)

    receive("subscribe", _RX, b"", 0, notify)
    with pytest.raises(ValueError, match="startup clock"):
        write(_UP)
    write("07041c010200173b3a")  # Sunday clock vector
    write("00c0")
    assert replies == [(_RX, bytes.fromhex(_SINGLE))]
    for other in ("05020000000101", "05020000000102"):
        with pytest.raises(ValueError, match="key"):
            write(other)
    write(_UP)
    with pytest.raises(ValueError, match="without STOP"):
        receive("before", "-", b"", 10, notify)
    with pytest.raises(ValueError, match="before STOP"):
        write("05020000000200")
    write(_STOP)
    receive("before", "-", b"", 100, notify)
    intended = recipe.bed.intended
    message = "The bed is not connected. Check that it is powered on and in range, then try again."
    assert not intended("fault:link_loss", "BedNotConnectedError", message, declared=True)
    write(_UP)
    receive("disconnect", "-", b"", 450, notify)
    assert intended("fault:link_loss", "BedNotConnectedError", message, declared=True)
    assert not intended("fault:link_loss", "BedNotConnectedError", "other", declared=True)
    assert not intended("fault:link_loss", "BedNotConnectedError", message, declared=False)
