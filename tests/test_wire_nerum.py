"""Nerum 1.0.8 (12) live controls, corrected R1 fragments and three-alarm updates."""

import asyncio
import gzip
import json
from collections import defaultdict
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.nerum import build

_DIR = Path(__file__).parent / "fixtures/nerum"
_BUILDERS = json.loads(gzip.decompress((_DIR / "builders.json.gz").read_bytes()))
_KEYS = {
    (row["protocol"].lower(), row["function"], row["subfunction"]): row["expected"]
    for row in _BUILDERS
    if row["payload"] is None
}
_P3_QUERIES = {
    row["payload"][0]: row["expected"]
    for row in _BUILDERS
    if (row["protocol"], row["function"], row["subfunction"]) == ("P3", 13, 0)
    and row["payload"] in ([0, 0, 0, 0], [1, 0, 0, 0], [2, 0, 0, 0])
}
_ALARMS = json.loads((_DIR / "alarms.json").read_text())
_PARSERS = json.loads((_DIR / "parsers.json").read_text())
_BT = "-0000-1000-8000-00805f9b34fb"
_NUS = "-b5a3-f393-e0a9-e50e24dcca9e"
_ROUTES = {
    "p1": ("00001001" + _BT, "00001002" + _BT),
    "p2": ("0000ffe9" + _BT, "0000ffe4" + _BT),
    "p3": ("6e400002" + _NUS, "6e400003" + _NUS),
}


def test_route_clock_and_live_command_boundaries() -> None:
    _, layout = wire_inputs.case("nerum")
    _, nordic = wire_inputs.case("nerum:p3:4")
    tx, rx = _ROUTES["p2"]
    route = Route("nerum", None, "renamed", layout, {"ble_device_name": "OKIN-unit"})
    assert build(replace(route, variant="p1")) is None
    assert build(replace(route, entry_data={"product_type": "5"})) is None
    assert (
        build(replace(route, layout={**layout, "services": {"0000ffe5" + _BT: [tx, rx]}})) is None
    )
    assert (
        build(replace(route, layout={**layout, "properties": {tx: ["read"], rx: ["notify"]}}))
        is None
    )
    smart = replace(route, entry_data={"ble_device_name": "SMARTBED"})
    assert build(smart) is None
    assert build(replace(smart, layout=nordic)) is not None
    recipe = build(route)
    assert recipe is not None
    bed = recipe.bed
    reports = []

    def send(raw: str, at: int) -> None:
        bed.respond("write", tx, bytes.fromhex(raw), at, lambda u, d: reports.append((u, d.hex())))

    clock = _KEYS["p2", 21, 0]
    with pytest.raises(ValueError, match="Unexpected"):
        send(clock, 207)
    bed.respond("subscribe", rx, b"", 0, lambda *_: None)
    with pytest.raises(ValueError, match="startup"):
        send(clock, 206)
    send(clock, 207)
    for invalid in (
        _KEYS["p2", 3, 1],
        _KEYS["p2", 12, 0],
        _KEYS["p2", 18, 5],
        "e6fe16010000000005",
    ):
        with pytest.raises(ValueError, match="Unknown"):
            send(invalid, 300)
    send(_KEYS["p2", 1, 1], 300)
    assert reports == [(rx, _PARSERS[11]["hex"])]
    with pytest.raises(ValueError, match="300 ms"):
        send(_KEYS["p2", 1, 2], 600)
    with pytest.raises(ValueError, match="STOP"):
        send(_KEYS["p2", 6, 0], 599)
    send(_KEYS["p2", 1, 1], 600)
    assert reports[-1] == (rx, _PARSERS[12]["hex"])
    for at in (1000, 1300):
        with pytest.raises(ValueError, match="Unfinished"):
            bed.respond("before", "-", b"", at, lambda *_: None)
        send(_KEYS["p2", 6, 0], at)
    send(clock, 1400)
    with pytest.raises(ValueError, match="bank"):
        send(_ALARMS[0]["expected"][:-2] + "00", 1700)
    send(_KEYS["p2", 13, 0], 1707)
    assert reports[-1] == (rx, _PARSERS[16]["hex"])
    assert bed.intended("sync_clock", "ValueError", "This bed has no clock", declared=False) is None


def test_p3_requires_slot_order_and_rejects_a_new_unselectable_wake_action() -> None:
    _, layout = wire_inputs.case("nerum:p3:4")
    recipe = build(Route("nerum", "p3", "renamed", layout, {"product_type": "4"}))
    assert recipe is not None
    tx, rx = _ROUTES["p3"]

    def send(raw: str, at: int) -> None:
        recipe.bed.respond(
            "write", tx, bytes.fromhex(raw), at, lambda *_: pytest.fail("early report")
        )

    recipe.bed.respond("subscribe", rx, b"", 0, lambda *_: None)
    send(_KEYS["p3", 21, 0], 207)
    with pytest.raises(ValueError, match="queries start"):
        send(_P3_QUERIES[1], 300)
    send(_KEYS["p3", 21, 0], 400)
    with pytest.raises(ValueError, match="updates start"):
        send("07060006082d000000", 500)
    # A new type 9 (code 8) is absent from the wake picker, even though the parser knows it.
    with pytest.raises(ValueError, match="alarm slot"):
        send("07058208061e000100", 500)
    send("07058205061e000100", 500)
    with pytest.raises(ValueError, match="sequence"):
        send("0707ff07173b000100", 600)
    send("07060006082d000000", 600)
    send("0707ff07173b000100", 700)
    with pytest.raises(ValueError, match="Unfinished"):
        recipe.bed.respond("before", "-", b"", 800, lambda *_: None)


def _release(stop: str, end: int, *, duplicate: bool = False) -> list[tuple[int, str]]:
    offsets = (300, 307, 600, 607) if duplicate else (300, 600)
    return [(end + t, stop) for t in offsets]


@pytest.mark.parametrize("instant", [0, 1])
def test_live_buttons_leases_and_reconnect_on_each_protocol(instant: int) -> None:
    snapshot = wire_store.load(family="nerum")
    seen = set()
    for case in snapshot["scenarios"].values():
        wire_store.require_full(case)
        info = case["info"]
        setup = info["setup"]
        layout = setup["entry_data"]["product_type"]
        variant = setup["protocol_variant"]
        seen.add((variant, layout))
        protocol = variant or "p2"
        tx, rx = _ROUTES[protocol]
        assert info["time_controls"] == ([] if protocol == "p1" else ["clock", "alarm"])
        overlay = info["second"] if instant else {}
        rows = dict(wire_contract.ordered(case["commands"], overlay.get("commands", {})))
        run = wire_contract.timeline(case, snapshot["chars"], instant)
        frames: defaultdict[str, list[tuple[int, str]]] = defaultdict(list)
        subscriptions = []
        for i, op in enumerate(run.operations, 1):
            if op.kind == "notify":
                assert op.characteristic == rx
                subscriptions.append((i, op.command))
            else:
                assert op.kind is True and op.characteristic == tx
                frames[op.command].append((op.at_ms - rows[op.command]["at_ms"], op.payload.hex()))
        assert subscriptions[0] == (1, "connect")
        _check_controls(protocol, layout, rows, frames)
        interrupted = overlay.get("interrupted_writes", info.get("interrupted_writes", []))
        if layout == "4":
            assert len(subscriptions) == 2
            index, reconnect = subscriptions[1]
            assert (
                reconnect == "reconnect:fault:link_loss"
                and rows[reconnect]["call"]["first_handle"] == 257
            )
            fault = rows["fault:link_loss"]
            at = fault["at_ms"]
            assert fault["intended"] and fault["elapsed_ms"] == 607
            assert interrupted == [[index - 1, at + 307]]
            assert [
                at + 303,
                "before:fault:link_loss",
                "disconnect",
                "-",
                "",
                "link_loss",
            ] in run.device
            moves = [(t, _KEYS[protocol, 1, 1]) for t in (0, 300)]
            assert frames["fault:link_loss"] == moves
            assert frames["after_reconnect:back_up"] == moves + _release(
                _KEYS[protocol, 6, 0], 450, duplicate=True
            )
        else:
            assert len(subscriptions) == 1 and not interrupted
        if protocol == "p1":
            _check_p1(rows, frames, run, layout == "4")
        else:
            _check_updates(
                protocol, rows, frames, instant, snapshot["capture"]["instants"][instant]
            )
            _check_reports(protocol, run, instant, layout == "4")
    assert seen == {(p, page) for p in _ROUTES for page in ("nerum", "2", "3", "4")} | {
        (None, "nerum")
    }


def _check_controls(protocol: str, layout: str, rows: dict, frames: dict) -> None:
    stop = _KEYS[protocol, 6, 0]
    assert frames["stop_all"] == _release(stop, 0)
    axes = ["back", "legs"]
    if layout != "nerum":
        axes.append("both")
    if layout in ("3", "4"):
        axes.append("head")
    if layout == "4":
        axes.append("lumbar")
    controls = {
        axis + "_" + direction: (fn, sub)
        for fn, axis in enumerate(axes, 1)
        for sub, direction in ((1, "up"), (2, "down"))
    }
    controls.update(
        flat=(7, 0),
        anti_snore=(8, 0),
        lounge=(9, 0),
        memory_1=(10, 0),
        zero_g=(11, 0),
        light=(14, 0),
    )
    if layout != "nerum":
        controls["tv"] = (12, 0)
    if protocol != "p1":
        controls["memory_2"] = (22, 0)
        assert frames["button:nerum_light"] == [
            (t, _KEYS[protocol, 14, 0]) for t in range(0, 3000, 300)
        ] + _release(stop, 3000)
    assert {
        name.removeprefix("hold_") for name in rows if name.startswith("hold_")
    } == controls.keys()
    for name, (fn, sub) in controls.items():
        hold = [(t, _KEYS[protocol, fn, sub]) for t in (0, 300, 600, 900)]
        assert frames["hold_" + name] == hold + _release(
            stop, 1000, duplicate=fn <= 5 and layout != "nerum"
        )
    for name, end in (("lease:expire", 2000), ("lease:stop", 1375)):
        row = rows[name]
        call = row["call"]
        assert (call["mode"], call["duration_ms"], call["renew_after_ms"]) == ("stream", 1200, 800)
        active = [(t, _KEYS[protocol, 1, 1]) for t in range(0, end, 300)]
        assert (row["ended_ms"], row["before_release"]) == (end, len(active))
        assert frames[name] == active + _release(stop, end, duplicate=layout != "nerum")


def _updates(run: wire_contract.Timeline, event: int, at: int) -> dict:
    return {
        key: value
        for ms, n, kind, key, value in run.published
        if (ms, n, kind) == (at, event, "state")
    }


def _check_p1(rows: dict, frames: dict, run: wire_contract.Timeline, loss: bool) -> None:
    assert not frames["connect"] and not frames.get("reconnect:fault:link_loss")
    for key in ("sync_clock", "lights_on", "lights_off"):
        assert rows[key]["intended"] and not frames[key]
    light = [(t, _KEYS["p1", 14, 0]) for t in range(0, 3000, 300)] + _release(
        _KEYS["p1", 6, 0], 3000
    )
    assert frames["lights_toggle"] == frames["light:known_on"] == frames["light:known_off"] == light
    # Signed 20 80 does not publish a switch state. Full 20 50 reports unlock both directions.
    full = {"hold_light": False, "light:known_on": True, "light:known_off": False}
    if loss:
        assert frames["after_reconnect:light"] == light
        full["after_reconnect:light"] = True
    observed = {}
    for i, (at, trigger, kind, uuid, raw, link) in enumerate(run.device, 1):
        state = _updates(run, i, at)
        if kind == "disconnect":
            assert state == {"under_bed_lights_on": None}
            continue
        op = run.operations[trigger - 1]
        assert uuid == _ROUTES["p1"][1] and at == op.at_ms + 7
        assert link == int(op.command == "after_reconnect:light")
        if raw == _PARSERS[4]["hex"]:
            assert not state and op.payload.hex() == _KEYS["p1", 10, 0]
        elif op.command == "lights_toggle":
            assert not state and raw == _PARSERS[3]["hex"]
            assert (
                at
                < rows["lights_on"]["at_ms"]
                <= rows["lights_off"]["at_ms"]
                < rows["hold_light"]["at_ms"]
            )
        else:
            on = full[op.command]
            assert raw == (_PARSERS[0]["hex"] if on else "a55a000007205000010203020001")
            assert state == {
                "nerum_head_massage": 1,
                "nerum_foot_massage": 2,
                "nerum_minutes": 30,
                "nerum_wave": 2,
                "nerum_massage": True,
                "under_bed_lights_on": on,
            }
        observed[op.command] = raw
    assert full.keys() | {"lights_toggle", "memory_recall_1"} <= observed.keys()


def _check_updates(protocol: str, rows: dict, frames: dict, instant: int, spec: dict) -> None:
    local = (
        datetime.fromisoformat(spec["utc"]).replace(tzinfo=UTC).astimezone(ZoneInfo(spec["zone"]))
    )
    p2 = protocol == "p2"

    def clock(name: str, offset: int) -> tuple[int, str]:
        d = local + timedelta(milliseconds=rows[name]["at_ms"] + offset)
        if p2:
            data = bytes(
                (0xE7, 0x80, 1, d.year - 1900, d.month - 1, d.day, d.hour, d.minute, d.second)
            )
            return offset, (data + bytes((255 - sum(data) % 256,))).hex()
        data = bytes(
            (7, 4, d.year - 2000, d.month, d.day, d.isoweekday() % 7, d.hour, d.minute, d.second)
        )
        return offset, data.hex()

    assert frames["connect"] == [clock("connect", 200)]
    assert frames["sync_clock"] == [clock("sync_clock", 0)]
    if "reconnect:fault:link_loss" in rows:
        assert frames["reconnect:fault:link_loss"] == [clock("reconnect:fault:link_loss", 200)]
    query = [(0, _KEYS[protocol, 13, 0])]
    if p2:
        assert frames["alarm:readback"] == query
    else:
        query = [(slot * 200, _P3_QUERIES[slot]) for slot in range(3)]
    assert frames["button:nerum_alarm_refresh"] == query
    # 02:45 has passed on Friday in UTC, but is still ahead on Thursday in Kathmandu.
    once = ("40", "10")[instant]
    expected = {
        "alarm:once": (
            "ed8003022d4011082d0013173bff1264"
            if not instant
            else "ed8003022d1011082d0013173bff1294",
            f"0705{once}05022d000100",
            "0707ff07173b000100",
        ),
        "alarm:weekly": (_ALARMS[0]["expected"], "07058205061e000100", "0707ff07173b000100"),
        "alarm:daily": (
            "ed8003061e8211082d00130000ff127f",
            "07058205061e000100",
            "0707ff070000000100",
        ),
        "alarm:disable": (
            "ed8003061e8211082d0013000000127e",
            "07058205061e000100",
            _ALARMS[-1]["expected"],
        ),
    }
    for name, (bank, first, third) in expected.items():
        start = 7 if p2 else 407
        assert rows[name]["step_starts"] == [[0, 0], [start, len(query)]]
        writes = (
            [(307, bank)]
            if p2
            else [
                (507, first),
                (607, "07060006082d000000"),
                (707, third),
                *((807 + t, raw) for t, raw in query),
            ]
        )
        assert frames[name] == [*query, clock(name, start), *writes]


def _check_reports(protocol: str, run: wire_contract.Timeline, instant: int, loss: bool) -> None:
    p2 = protocol == "p2"
    reports: defaultdict[int, list[tuple]] = defaultdict(list)
    link = 0
    fragments = 0
    for i, (at, trigger, kind, uuid, raw, connection) in enumerate(run.device, 1):
        if kind == "disconnect":
            link += 1
            continue
        assert kind == "notify" and uuid == _ROUTES[protocol][1] and connection == link
        op = run.operations[trigger - 1]
        state = _updates(run, i, at)
        if op.kind == "notify":
            assert p2 and not state and at == op.at_ms
            assert raw == _PARSERS[12 if link else 17]["hex"]
            continue
        assert at == op.at_ms + 7
        if p2 and raw == _PARSERS[11]["hex"]:
            assert not state and op.payload.hex() == _KEYS["p2", 1, 1]
            continue
        if p2 and raw == _PARSERS[12]["hex"]:
            assert run.device[i - 2][4] == _PARSERS[11]["hex"]
            assert state == {
                "nerum_head_massage": 3,
                "nerum_foot_massage": 3,
                "nerum_minutes": 20,
                "nerum_wave": 3,
                "nerum_massage": True,
            }
            fragments += 1
            continue
        if p2:
            assert op.payload.hex() == _KEYS["p2", 13, 0]
            slots = (1, 2, 3)
        else:
            slot = {"00c0": 1, "00d0": 2, "00e0": 3}[op.payload.hex()]
            assert raw.startswith(f"00{slot + 11:02x}")
            slots = (slot,)
        if op.command == "button:nerum_alarm_refresh":
            assert raw == _PARSERS[16 if p2 else 5 + slots[0]]["hex"]
        assert len(state) == 2 * len(slots)
        for slot in slots:
            key = f"nerum_alarm_{slot}"
            detail = state[key + "_detail"]
            reports[slot].append(
                (
                    state[key],
                    detail["enabled"],
                    detail["action"],
                    detail["days"],
                    detail["recurring"],
                )
            )
    assert link == int(loss)
    if p2:
        assert fragments and run.device[0][4] == _PARSERS[17]["hex"]
        if loss:
            drop = next(i for i, v in enumerate(run.device) if v[2] == "disconnect")
            assert [v[4] for v in run.device[drop - 1 : drop + 4]] == [
                _PARSERS[11]["hex"],
                "",
                "000400",
                _PARSERS[11]["hex"],
                "000400",
            ]
    days = ["sunday", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday"]
    monday = ("06:30", True, "memory_1", ["monday"], True)
    once = ("02:45", True, "memory_1", ["thursday" if instant else "saturday"], False)
    peer = ("08:45", False, "memory_2", [], False)
    night = ("23:59", True, "light", days, True)
    daily = ("00:00", True, "light", days, True)
    disabled = ("00:00", False, "light", [] if p2 else days, not p2)
    # P2 reads before changes and once at the end. P3 also reads after each write.
    assert reports[1] == [monday] * 2 + [once] * (1 if p2 else 2) + [monday] * (3 if p2 else 5)
    assert reports[2] == [peer] * (6 if p2 else 9)
    assert reports[3] == [night] * (4 if p2 else 6) + [daily] * (1 if p2 else 2) + [disabled]


def test_stale_preflight_reply_changes_the_next_three_slot_write() -> None:
    snapshot = wire_store.load(family="nerum")
    sid = "nerum:p3:4"
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire_snapshot.replay(snapshot, [sid], require_full=True)) == {}
        events = snapshot["scenarios"][sid]["info"]["device"]
        assert events[-4][4] == "000e0000ff0700000001"
        events[-4][4] = events[2][4]
        failure = runner.run(wire_snapshot.replay(snapshot, [sid], require_full=True))
        assert "command alarm:disable" in failure[sid]
