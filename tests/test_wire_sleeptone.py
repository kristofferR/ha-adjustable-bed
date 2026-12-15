"""Both Sleeptone transports, two local clocks and renewed movement leases."""

from collections import defaultdict
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from scripts import wire_contract, wire_inputs, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.sleeptone import build

VECTORS = wire_contract.read_json(Path(__file__).parent / "fixtures/sleeptone.json")


def test_wrong_transport_or_unreleased_key_is_rejected():
    _, layout = wire_inputs.case("sleeptone")
    route = Route("sleeptone", "box15", "test", layout, {})
    assert build(replace(route, variant="box24")) is None
    spec = VECTORS["box15"]
    tx, rx = spec["write"], spec["notify"]
    no_response = {**layout, "properties": {tx: ["write-without-response"], rx: ["notify"]}}
    assert build(replace(route, layout=no_response)) is None
    recipe = build(route)
    assert recipe is not None

    def send(action, uuid, at, key=None):
        data = bytes.fromhex(spec["frames"][key]) if key else b""
        recipe.bed.respond(action, uuid, data, at, lambda *_: None)

    with pytest.raises(ValueError, match="Unexpected"):
        send("write", tx, 0, "back_up")
    send("subscribe", rx, 0)
    send("write", tx, 200, "back_up")
    with pytest.raises(ValueError, match="refresh"):
        send("write", tx, 400, "back_down")
    with pytest.raises(ValueError, match="missing STOP"):
        send("before", "-", 500)
    send("write", tx, 520, "stop")
    send("before", "-", 521)


@pytest.mark.parametrize("instant", [0, 1])
def test_two_way_status_clock_and_renewed_lease(instant):
    snapshot = wire_store.load(family="sleeptone")
    frozen = snapshot["capture"]["instants"][instant]
    base = datetime.fromisoformat(frozen["utc"]).replace(tzinfo=UTC)
    routes = set()
    for case in snapshot["scenarios"].values():
        wire_store.require_full(case)
        info = case["info"]
        route = info["setup"]["protocol_variant"]
        routes.add(route)
        spec = VECTORS[route]
        rows = dict(
            wire_contract.ordered(case["commands"], info["second"]["commands"] if instant else {})
        )
        run = wire_contract.timeline(case, snapshot["chars"], instant)
        frames = defaultdict(list)
        for index, op in enumerate(run.operations):
            if op.kind == "notify":
                assert index == 0 and op.characteristic == spec["notify"]
            else:
                assert op.kind is True and op.characteristic == spec["write"]
                frames[op.command].append((op.at_ms - rows[op.command]["at_ms"], op.payload.hex()))
        commands = spec["frames"]
        assert frames["stop_all"] == [(200, commands["stop"])]
        for name, end in (("lease:expire", 2000), ("lease:stop", 1475)):
            assert rows[name]["call"]["renew_after_ms"] == 750
            active = [(t, commands["back_up"]) for t in range(200, end, 200)]
            assert (rows[name]["ended_ms"], rows[name]["before_release"]) == (end, len(active))
            assert frames[name] == [*active, (end + 200, commands["stop"])]
        ((delay, value),) = frames["sync_clock"]
        assert delay == 200
        moment = (base + timedelta(milliseconds=rows["sync_clock"]["at_ms"])).astimezone(
            ZoneInfo(frozen["zone"])
        )
        raw = bytes.fromhex(value)
        if route == "box15":
            assert raw[:3] == b"\xe7\x80\x01" and sum(raw) % 256 == 255
            assert tuple(raw[3:-1]) == (
                moment.year - 1900,
                moment.month,
                moment.day,
                moment.hour,
                moment.minute,
                moment.second,
            )
        else:
            assert raw[:2] == b"\x07\x04"
            assert tuple(raw[2:]) == (
                moment.year - 2000,
                moment.month,
                moment.day,
                moment.isoweekday(),
                moment.hour,
                moment.minute,
                moment.second,
            )
        state = {name: value for _, _, kind, name, value in info["published"] if kind == "state"}
        assert (state["massage_timer"], state["massage_wave"]) == (
            (20, 3) if route == "box15" else (30, 2)
        )
        assert state["alarm_enabled"] is (route == "box15")
        assert state["alarm_time"] == ("06:45" if route == "box15" else "00:00")
        assert frames["set_alarm:off"] == [(200, commands["alarm_disable"])] + (
            [(t, commands["query_alarm"]) for t in (600, 800)] if route == "box24" else []
        )
    assert routes == set(VECTORS)
