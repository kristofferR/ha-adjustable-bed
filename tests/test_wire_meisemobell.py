"""마이저모벨 1.2.8, the two com.okin.meisemobell assets. meise.motion is separate."""

from collections import defaultdict
from dataclasses import replace

import pytest

from scripts import wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.meisemobell import build
from scripts.wire_contract import ordered, timeline

_FFE_TX = "0000ffe9-0000-1000-8000-00805f9b34fb"
_FFE_RX = "0000ffe4-0000-1000-8000-00805f9b34fb"
_NUS = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_P2 = "meisemobell:24_xx_xx"
_QUERY = "e180039b"
_BOTH = "ed8003061e8211072d841300"
_CLEAR = "ed8003000000000000000000"
_MONDAY = "ed8003061e82110000000000"
_SLOT_2 = "a50d00008205061e0001"


@pytest.mark.parametrize("sid", ("meisemobell", _P2))
@pytest.mark.parametrize("instant", (0, 1))
def test_asset_clock_holds_resets_and_alarm_readback(sid: str, instant: int) -> None:
    fixture = wire_store.load(family="meisemobell")
    case = fixture["scenarios"][sid]
    info = case["info"]
    assert info["receiver"] == "model" and not info.get("gaps")
    assert info["time_controls"] == ["clock", "alarm"]
    rows = dict(ordered(case["commands"], info["second"]["commands"] if instant else {}))
    stream = timeline(case, fixture["chars"], instant)
    p1 = sid == "meisemobell"
    tx, rx = (_FFE_TX, _FFE_RX) if p1 else (_TX, _RX)
    assert dict(info["setup"]["gatt"]["services"]) == (
        {
            "0000ffe5-0000-1000-8000-00805f9b34fb": [tx],
            "0000ffe0-0000-1000-8000-00805f9b34fb": [rx],
        }
        if p1
        else {_NUS: [tx, rx]}
    )
    assert info["setup"]["protocol_variant"] == ("15_22_15a" if p1 else "24_xx_xx")
    writes: dict[str, list[tuple[int, str]]] = defaultdict(list)
    subscribed = []
    for op in stream.operations:
        if op.kind == "notify":
            assert op.characteristic == rx
            subscribed.append(op.command)
        else:
            assert op.kind is False and op.characteristic == tx
            writes[op.command].append((op.at_ms - rows[op.command]["at_ms"], op.payload.hex()))
    assert subscribed == ["connect", "reconnect:fault:link_loss"]
    if p1:
        clocks = (
            ("e780017e00020304050b", "e780017e0610021338b6"),
            ("e780017e000203050f00", "e780017e0610021506e6"),
            ("e780017e0002030536d9", "e780017e061002152dbf"),
        )
    else:
        clocks = (
            ("07041a010205030405", "07041a071004021338"),
            ("07041a01020503050f", "07041a071004021506"),
            ("07041a010205030534", "07041a07100402152b"),
        )
    for name, clock in zip(
        ("connect", "sync_clock", "reconnect:fault:link_loss"), clocks, strict=True
    ):
        assert writes[name] == [(0, clock[instant])]

    up = "e6fe16010000000004" if p1 else "05020000000100"
    stop = "e6fe16000000000005" if p1 else "05020000000000"
    memory = "e6fe16000004000001" if p1 else "05020004000000"
    reset = "e6fe160010000800ed" if p1 else "05020800100000"
    assert writes["memory_program_2"] == [(t, memory) for t in range(0, 5000, 300)] + [
        (5000, stop),
        (5100, stop),
    ]
    for name, count, end, releases in (
        ("lease:expire", 7, 2000, (2000, 2100)),
        ("lease:stop", 5, 1375, (1375, 1475, 1482, 1582)),
    ):
        call = rows[name]["call"]
        assert (call["mode"], call["duration_ms"], call["renew_after_ms"]) == ("stream", 1200, 800)
        assert (rows[name]["before_release"], rows[name]["ended_ms"]) == (count, end)
        assert writes[name] == [(300 * i, up) for i in range(count)] + [(t, stop) for t in releases]
    lost = rows["fault:link_loss"]
    assert lost["intended"] and (lost["error"], lost["elapsed_ms"]) == ("BedNotConnectedError", 600)
    assert writes["fault:link_loss"] == [(0, up), (300, up)]
    assert [
        lost["at_ms"] + 450,
        "before:fault:link_loss",
        "disconnect",
        "-",
        "",
        "link_loss",
    ] in stream.device

    # A completed 31-frame reset has no final STOP. Reset settings closes alarms first.
    close = (
        [(0, "ed80030000000000000000000000008f"), (357, _QUERY), (707, _QUERY)]
        if p1
        else [(0, "070500000000000000"), (107, "070600000000000000")]
    )
    assert writes["button:meisemobell_close_alarms"] == close
    assert writes["button:meisemobell_reset_memories"] == [(t, reset) for t in range(0, 6200, 200)]
    assert writes["button:meisemobell_reset_settings"] == close + [
        (t, reset) for t in range(2000, 8200, 200)
    ]

    week = ("40", "10")[instant]
    first, second = (1, 2) if p1 else (2, 1)
    if p1:
        queries = [(357, _QUERY), (707, _QUERY)]
        assert writes["alarm:monday"] == [(0, "ed8003061e82110000000000000000d8"), *queries]
        assert writes["alarm:tuesday"] == [(0, "ed8003061e8211072d8413000000000d"), *queries]
        assert writes["alarm:disable"] == [(0, "ed800300000000072d841300000000c4"), *queries]
        once = ("ed80030300400f072d84130000000072", "ed80030300100f072d841300000000a2")[instant]
        # Reconnect invalidated the cached sibling, so read both before changing one.
        assert writes["alarm:once"] == [
            (0, _QUERY),
            (300, _QUERY),
            (307, once),
            (664, _QUERY),
            (1014, _QUERY),
        ]
        assert writes["alarm:refresh"] == [(0, _QUERY), (300, _QUERY)]
    else:
        queries = [(107, "00c0"), (114, "00d0")]
        assert writes["alarm:monday"] == [(0, "07068205061e000100"), *queries]
        assert writes["alarm:tuesday"] == [(0, "07058406072d000100"), *queries]
        assert writes["alarm:disable"] == [(0, "070600000000000000"), *queries]
        assert writes["alarm:once"] == [(0, f"0706{week}030300000100"), *queries]
        assert writes["alarm:refresh"] == [(0, "00c0"), (7, "00d0")]

    reports: dict[str, list[str]] = defaultdict(list)
    reported = {}
    generation = 0
    for ordinal, (at, trigger, kind, uuid, data, handle) in enumerate(stream.device, 1):
        if kind == "disconnect":
            generation += 1
            continue
        query = stream.operations[trigger - 1]
        assert (at, kind, uuid, handle) == (query.at_ms + 7, "notify", rx, generation)
        assert query.payload.hex() == {"ed80": _QUERY, "a50c": "00c0", "a50d": "00d0"}[data[:4]]
        reports[query.command].append(data)
        for t, i, k, field, value in stream.published:
            if (t, i, k) == (at, ordinal, "state"):
                reported[query.command, field] = value
    assert all(
        row[3].startswith("meisemobell_alarm_") or row[3:] == ["meisemobell_massage_time", None]
        for row in stream.published
    )
    if p1:
        assert reports["button:meisemobell_close_alarms"] == [_CLEAR] * 2
        assert reports["alarm:monday"] == [_MONDAY] * 2
        assert reports["alarm:tuesday"] == [_BOTH] * 2
        assert reports["alarm:once"] == [_BOTH] * 2 + [f"ed80030300{week}0f072d841300"] * 2
    else:
        assert reports["alarm:monday"] == ["a50c0000000000000000", _SLOT_2]
        assert reports["alarm:tuesday"] == ["a50c00008406072d0001", _SLOT_2]
        assert reports["alarm:once"] == ["a50c00008406072d0001", f"a50d0000{week}0303000001"]
    assert reports["alarm:refresh"] == reports["alarm:once"][-2:]
    assert reported["alarm:disable", f"meisemobell_alarm_{first}_enabled"] is False
    assert reported["alarm:disable", f"meisemobell_alarm_{second}"] == "07:45"
    assert reported["alarm:disable", f"meisemobell_alarm_{second}_enabled"] is True
    for name, slot, time, mask, mode in (
        ("alarm:monday", first, "06:30", 130, 17 if p1 else 5),
        ("alarm:tuesday", second, "07:45", 132, 19 if p1 else 6),
        ("alarm:once", first, "03:00", int(week, 16), 15 if p1 else 3),
    ):
        field = f"meisemobell_alarm_{slot}"
        sent = rows[name]["at_ms"] + (314 if name == "alarm:once" and p1 else 7)
        assert any(
            t == sent and key == field + "_source" and value == "sent"
            for t, _, _, key, value in stream.published
        )
        assert [
            reported[name, field + suffix]
            for suffix in ("", "_enabled", "_week", "_type", "_source")
        ] == [time, True, mask, mode, "reported"]


@pytest.mark.parametrize("sid", ("meisemobell", _P2))
async def test_stale_alarm_changes_the_table_write_or_reported_slot(sid: str) -> None:
    fixture = wire_store.load(family="meisemobell")
    assert await wire_snapshot.replay(fixture, [sid], require_full=True) == {}
    events = fixture["scenarios"][sid]["info"]["device"]
    if sid == "meisemobell":
        # The final pre-read selects the sibling saved in the next full-table write.
        row = next(row for row in reversed(events) if row[4] == _BOTH)
        row[4] = _MONDAY
    else:
        row = next(row for row in events if row[4] == _SLOT_2)
        row[4] = "a50d0000000000000000"
    errors = await wire_snapshot.replay(fixture, [sid], require_full=True)
    assert ("command alarm:once write 1" if sid == "meisemobell" else "published") in errors[sid]


def test_assets_are_explicit_and_reset_is_distinct_from_release() -> None:
    layout = {
        "services": {_NUS: [_TX, _RX]},
        "properties": {_TX: ["write-without-response"], _RX: ["notify"]},
    }
    route = Route("meisemobell", "24_xx_xx", "label", layout, {})
    assert build(replace(route, bed_type="meise_motion")) is None
    assert build(replace(route, variant="15_22_15a")) is None
    assert build(replace(route, layout={**layout, "properties": {_TX: ["write"]}})) is None
    recipe = build(route)
    assert recipe
    receive = recipe.bed.respond

    def notify(uuid: str, data: bytes) -> None:
        pytest.fail("Only an alarm query has a reply")

    def write(frame: str, at: int) -> None:
        receive("write", _TX, bytes.fromhex(frame), at, notify)

    receive("subscribe", _RX, b"", 0, notify)
    write("07041a0b1b05061e00", 0)
    with pytest.raises(ValueError, match="frame"):
        write("07078205061e000101", 7)  # Minamoto's corrected slot 2
    with pytest.raises(ValueError, match="key"):
        write("05020000200000", 7)
    write("05020004000000", 7)
    write("05020000000000", 307)
    with pytest.raises(ValueError, match="still active"):
        receive("before", "-", b"", 308, notify)
    write("05020000000000", 407)
    write("05020800100000", 507)
    with pytest.raises(ValueError, match="still active"):
        receive("before", "-", b"", 508, notify)
    # Reset cancellation does get both STOPs.
    write("05020000000000", 607)
    write("05020000000000", 707)
    receive("before", "-", b"", 708, notify)

    intended = recipe.bed.intended
    message = "The bed is not connected. Check that it is powered on and in range, then try again."
    assert not intended("fault:link_loss", "BedNotConnectedError", message, declared=True)
    write("05020000000100", 800)
    receive("disconnect", "-", b"", 1250, notify)
    assert intended("fault:link_loss", "BedNotConnectedError", message, declared=True)
    assert not intended("lease:expire", "BedNotConnectedError", message, declared=True)
    assert not intended("fault:link_loss", "BedNotConnectedError", "other", declared=True)
