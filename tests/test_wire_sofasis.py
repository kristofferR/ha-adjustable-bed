"""Pin the two-way Sofasis replay to both apps' frames, times and replies."""

import json
from collections import defaultdict

import pytest

from scripts import wire_contract, wire_inputs, wire_store
from scripts.wire_beds.sofasis import COMMAND, INFO, KEYS, MAIN, motors

SNAPSHOT = wire_store.load(family="sofasis")
SETUPS = wire_contract.read_json(wire_inputs.INPUT_DIR / "sofasis.json")["scenarios"]
RUN_MS = 8000


@pytest.mark.parametrize("sid", SNAPSHOT["scenarios"])
@pytest.mark.parametrize("instant", [0, 1])
def test_every_unit(sid: str, instant: int) -> None:
    case = SNAPSHOT["scenarios"][sid]
    wire_store.require_full(case)
    units = motors(SETUPS[sid]["receiver_options"]["units"])
    older = sid.endswith("older")
    commands = case["commands"]
    if instant:
        commands = {**commands, **case["info"]["second"]["commands"]}
    sent: dict[str, list[tuple[int, dict[str, object]]]] = defaultdict(list)
    kinds: dict[str, list[object]] = defaultdict(list)
    numbers = []
    for op in wire_contract.timeline(case, SNAPSHOT["chars"], instant).operations:
        kinds[op.command].append((op.kind, op.characteristic))
        if op.kind in ("read", "notify"):
            continue
        # The older layout only offers writes without a response.
        assert (op.kind, op.characteristic) == (not older, COMMAND)
        frame = json.loads(op.payload)
        numbers.append(frame.pop("id"))
        sent[op.command].append((op.at_ms - commands[op.command]["at_ms"], frame))

    assert sent["connect"] == [(0, {"op": "GET_LIST"})]
    assert ("read", INFO) not in kinds["connect"] if older else kinds["connect"][0] == ("read", INFO)
    # Numbers count up and start again only with a new connection.
    restart = numbers.index(1, 1)
    assert numbers[:restart] == list(range(1, restart + 1))
    assert not {frame.get("op") for rows in sent.values() for _, frame in rows} - {None, "GET_LIST"}

    def frame(mac: str, act: str, dur: int | None = None) -> dict[str, object]:
        target: dict[str, object] = {"t": "MASTER" if mac == MAIN else "NODE"}
        row = target | {"ch": "MOTOR1", "act": act} | ({} if mac == MAIN else {"mac": mac})
        return row if dur is None else row | {"dur": dur}

    for number, unit in enumerate(units, 1):
        key = "main" if unit.mac == MAIN else KEYS[unit.mac]
        # A unit that notices its ends runs there. The others get the apps' run time.
        dur = None if unit.senses else RUN_MS
        travel = unit.travel_ms if unit.senses else RUN_MS
        for action, act in (("open", "FWD"), ("close", "REV")):
            assert sent[f"cover:{key}_{action}"] == [
                (0, frame(unit.mac, act, dur)), (travel + 7, frame(unit.mac, "STOP")),
            ]
            assert sent[f"hold_{key}_{action}"] == [
                (0, frame(unit.mac, act)), (1000, frame(unit.mac, "STOP")),
            ]
            ms = 2000 if act == "FWD" else 1500
            name = "main" if unit.mac == MAIN else f"unit_{number}"
            assert sent[f"{name}:timed_{action}"] == [
                (0, frame(unit.mac, act, ms)), (ms + 7, frame(unit.mac, "STOP")),
            ]
        assert sent[f"cover:{key}_stop"] == [(0, frame(unit.mac, "STOP"))]
    stops = [frame(unit.mac, "STOP") for unit in units]
    assert [row for _, row in sent["stop_all"]] == stops
    # A renewed hold still starts the motor once.
    assert sent["lease:expire"] == [(0, frame(MAIN, "FWD")), (2000, frame(MAIN, "STOP"))]
    assert [row for _, row in sent["lease:stop"]] == [frame(MAIN, "FWD"), frame(MAIN, "STOP"), *stops]
    assert sent["fault:link_loss"] == [(0, frame(MAIN, "FWD"))]
