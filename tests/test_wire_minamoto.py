"""Minamoto Bed 1.1.4 motion, V40 and the audited December 3 inclined alarm vectors."""

from collections import defaultdict
from dataclasses import replace

import pytest

from scripts import wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.minamoto import build
from scripts.wire_contract import ordered, timeline

_FFE_TX = "0000ffe9-0000-1000-8000-00805f9b34fb"
_FFE_RX = "0000ffe4-0000-1000-8000-00805f9b34fb"
_NUS = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_TABLE = "e180039b"
_FRESH = "ed80030000000016058013"
_FIRST = "ed8003072dbe1116050013"
_INACTIVE = "a50c0eff00000000ff00"
_ACTIVE = "a50c0eff8205080aff01"


@pytest.mark.parametrize("sid", ("minamoto", "minamoto:p2"))
@pytest.mark.parametrize("instant", (0, 1))
def test_route_release_and_saved_schedules(sid: str, instant: int) -> None:
    fixture = wire_store.load(family="minamoto")
    case = fixture["scenarios"][sid]
    info = case["info"]
    assert info["receiver"] == "model" and not info.get("gaps")
    assert info["time_controls"] == ["clock", "alarm"]
    rows = dict(ordered(case["commands"], info["second"]["commands"] if instant else {}))
    stream = timeline(case, fixture["chars"], instant)
    regular = sid == "minamoto"
    tx, rx = (_FFE_TX, _FFE_RX) if regular else (_TX, _RX)
    assert dict(info["setup"]["gatt"]["services"]) == (
        {
            "0000ffe5-0000-1000-8000-00805f9b34fb": [tx],
            "0000ffe0-0000-1000-8000-00805f9b34fb": [rx],
        }
        if regular
        else {_NUS: [tx, rx]}
    )
    assert info["setup"]["advertisement_hex"] == (
        "05094f4b494e" if regular else "0909536d617274426564"
    )
    writes: dict[str, list[tuple[int, str]]] = defaultdict(list)
    subscribed = []
    for op in stream.operations:
        if op.kind == "notify":
            assert op.characteristic == rx
            subscribed.append(op.command)
        else:
            assert op.kind is regular and op.characteristic == tx
            writes[op.command].append((op.at_ms - rows[op.command]["at_ms"], op.payload.hex()))
    assert subscribed == ["connect", "reconnect:fault:link_loss"]
    assert not writes["connect"] and not writes["reconnect:fault:link_loss"]

    up = "e6fe16010000000004" if regular else "05020000000100"
    stop = "e6fe16000000000005" if regular else "05020000000000"
    m2 = "e6fe16000004000001" if regular else "05020000200000"
    assert writes["head_up"] == [(0, up), (107, stop), (407, stop)]
    assert writes["stop_all"] == [(100, stop), (400, stop)]
    assert writes["button:minamoto_memory_2"] == [(0, m2), (107, stop), (407, stop)]
    assert writes["memory_program_2"] == [(t, m2) for t in range(0, 5100, 300)] + [
        (5100, stop),
        (5400, stop),
    ]
    for name, count, end, releases in (
        ("lease:expire", 7, 2000, (2100, 2400)),
        ("lease:stop", 5, 1375, (1475, 1775, 1882, 2182)),
    ):
        call = rows[name]["call"]
        assert (call["mode"], call["duration_ms"], call["renew_after_ms"]) == ("stream", 1200, 800)
        assert (rows[name]["before_release"], rows[name]["ended_ms"]) == (count, end)
        assert writes[name] == [(300 * i, up) for i in range(count)] + [(t, stop) for t in releases]
    lost = rows["fault:link_loss"]
    assert lost["intended"] and (lost["error"], lost["elapsed_ms"]) == (
        "BedNotConnectedError",
        1000,
    )
    assert writes["fault:link_loss"] == [(0, up), (300, up)]
    assert [
        lost["at_ms"] + 450,
        "before:fault:link_loss",
        "disconnect",
        "-",
        "",
        "link_loss",
    ] in stream.device

    # Each diagnostic is tied to its own notification, even for same-time commands.
    reports: dict[str, list[str]] = defaultdict(list)
    states = {}
    subscription = 0
    for ordinal, (at, trigger, kind, uuid, data, generation) in enumerate(stream.device, 1):
        if kind == "disconnect":
            subscription += 1
            continue
        query = stream.operations[trigger - 1]
        assert (at, kind, uuid, generation) == (query.at_ms + 7, "notify", rx, subscription)
        assert (
            query.payload.hex() == {"ed8003": _TABLE, "a50c0e": "00c0", "a50d0e": "00d0"}[data[:6]]
        )
        reports[query.command].append(data)
        (state,) = [
            vals
            for t, i, k, key, vals in stream.published
            if (t, i, k, key) == (at, ordinal, "diagnostic", "alarm_reports")
        ]
        states[query.command] = state
    assert all(row[2] == "diagnostic" for row in stream.published)
    for slot in (1, 2):
        cold = f"button:minamoto_enable_alarm_{slot}"
        assert rows[cold]["error"] == "ServiceValidationError" and rows[cold]["intended"]
        assert not writes[cold]
        assert rows[f"alarm:enable_saved_{slot}"]["status"] == "ok"
    assert rows["alarm:duplicate_time"]["error"] == "ServiceValidationError"
    assert rows["alarm:duplicate_time"]["intended"]

    # 03:00 already passed on Friday in UTC, still ahead on Thursday in Kathmandu.
    week = ("40", "10")[instant]
    if regular:
        sync = ("e780017e000203041af6", "e780017e0610021411dc")[instant]
        assert writes["alarm:duplicate_time"] == [(0, _TABLE)]
        for name, payload in (
            ("set_1", "ed8003072dbe1116050013000000005e"),
            ("set_2", "ed8003072dbe111625c013000000007e"),
            ("disable_1", "ed8003072d00001625c013000000004d"),
            ("disable_2", "ed8003072d0000162500000000000020"),
            ("enable_saved_1", "ed8003072dbe11162500000000000051"),
            ("enable_saved_2", "ed8003072dbe111625c013000000007e"),
            (
                "once",
                ("ed8003030040111625c013000000002d", "ed8003030010111625c013000000005d")[instant],
            ),
        ):
            assert writes[f"alarm:{name}"] == [(0, _TABLE), (7, payload), (314, _TABLE)]
            assert reports[f"alarm:{name}"][-1] == payload[:22]
        assert reports["alarm:set_1"] == [_FRESH, _FIRST]
        assert reports["alarm:enable_saved_1"][0] == "ed8003072d000016250000"
    else:
        sync = ("07041a01020503041a", "07041a071004021411")[instant]
        assert writes["alarm:duplicate_time"] == [(0, "00c0"), (307, "00d0")]
        for name, payload in (
            ("set_1", "07058205080a000101"),
            ("set_2", "0706c0061625000101"),
            ("disable_1", "070500000000000000"),
            ("disable_2", "070600000000000000"),
            ("enable_saved_1", "07058205080a000101"),
            ("enable_saved_2", "0706c0061625000101"),
            ("once", f"0705{week}050300000101"),
        ):
            assert writes[f"alarm:{name}"] == [
                (0, "00c0"),
                (307, "00d0"),
                (314, payload),
                (621, "00c0"),
                (928, "00d0"),
            ]
        other = "a50d0effc0061625ff01"
        empty = "a50d0eff00000000ff00"
        assert reports["alarm:set_1"] == [_INACTIVE, empty, _ACTIVE, empty]
        assert reports["alarm:set_2"][-2:] == [_ACTIVE, other]
        assert reports["alarm:disable_1"][-2:] == [_INACTIVE, other]
        assert reports["alarm:disable_2"][-2:] == [_INACTIVE, empty]
        assert reports["alarm:once"] == [_ACTIVE, other, f"a50c0eff{week}050300ff01", other]
    assert writes["sync_clock"] == [(0, sync)]
    assert states["alarm:enable_saved_2"] == states["alarm:set_2"]
    assert [r["enabled"] for r in states["alarm:disable_2"]] == [False, False]
    assert states["alarm:once"] == [
        {
            "enabled": True,
            "hour": 3,
            "minute": 0,
            "weekdays": int(week, 16),
            "mode": 17 if regular else 5,
            "slot": 1,
        },
        {
            "enabled": True,
            "hour": 22,
            "minute": 37,
            "weekdays": 192,
            "mode": 19 if regular else 6,
            "slot": 2,
        },
    ]


@pytest.mark.parametrize(
    ("sid", "stale", "fresh"), (("minamoto", _FRESH, _FIRST), ("minamoto:p2", _INACTIVE, _ACTIVE))
)
async def test_stale_confirmation_changes_replay(sid: str, stale: str, fresh: str) -> None:
    fixture = wire_store.load(family="minamoto")
    assert await wire_snapshot.replay(fixture, [sid], require_full=True) == {}
    events = fixture["scenarios"][sid]["info"]["device"]
    confirmation = next(row for row in events if row[4] == fresh)
    confirmation[4] = stale
    errors = await wire_snapshot.replay(fixture, [sid], require_full=True)
    assert "alarm:set_1" in errors[sid]


def test_transport_is_independent_of_route_and_both_stops_are_required() -> None:
    layout = {"services": {_NUS: [_TX, _RX]}, "properties": {_TX: ["write"], _RX: ["indicate"]}}
    route = Route("minamoto", "p1", "label", layout, {})
    assert build(replace(route, variant="p2")) is None
    assert build(replace(route, variant=None)) is None
    assert build(replace(route, layout={**layout, "properties": {_RX: []}})) is None
    recipe = build(route)
    assert recipe
    receive = recipe.bed.respond

    def notify(uuid: str, data: bytes) -> None:
        pytest.fail("Motion produces no position reports")

    receive("subscribe", _RX, b"", 0, notify)
    receive("write", _TX, bytes.fromhex("e780017e0b01072d3a9f"), 0, notify)  # V27
    with pytest.raises(ValueError, match="checksum"):
        receive("write", _TX, bytes.fromhex("e6fe16010000000005"), 0, notify)
    receive("write", _TX, bytes.fromhex("e6fe16010000000004"), 0, notify)
    stop = bytes.fromhex("e6fe16000000000005")
    receive("write", _TX, stop, 100, notify)
    with pytest.raises(ValueError, match="both STOPs"):
        receive("before", "-", b"", 101, notify)
    receive("write", _TX, stop, 400, notify)
    receive("before", "-", b"", 400, notify)
    p2 = build(replace(route, variant="p2", layout={"services": layout["services"]}))
    assert p2
    p2.bed.respond("subscribe", _RX, b"", 0, notify)
    p2.bed.respond("write", _TX, bytes.fromhex("070419011a070d0607"), 0, notify)  # V30, Sunday
    with pytest.raises(ValueError, match="clock weekday"):
        p2.bed.respond("write", _TX, bytes.fromhex("070419011a000d0607"), 0, notify)
    with pytest.raises(ValueError, match="P2 frame"):
        p2.bed.respond("write", _TX, bytes.fromhex("0707c0061625000101"), 0, notify)
    intended = recipe.bed.intended
    detail = "Home Assistant has no saved schedule for alarm slot 1. Set its time and wake position first."
    assert intended(
        "button:minamoto_enable_alarm_1", "ServiceValidationError", detail, declared=True
    )
    assert not intended(
        "button:minamoto_enable_alarm_2", "ServiceValidationError", detail, declared=True
    )
    assert not intended("alarm:enable_saved_1", "ServiceValidationError", detail, declared=True)
