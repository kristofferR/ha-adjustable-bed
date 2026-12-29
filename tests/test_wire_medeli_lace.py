"""Status feedback during a fragmented Medeli or Lace history transfer."""

import pytest

from scripts import wire_contract, wire_store


@pytest.mark.parametrize("scenario", ["medeli", "medeli:lumbar"])
@pytest.mark.parametrize("instant", [0, 1])
def test_medeli_echo_retries_and_exhaustion(scenario, instant):
    snapshot = wire_store.load(family="medeli_lace")
    case = snapshot["scenarios"][scenario]
    wire_store.require_full(case, snapshot)
    write_ms = snapshot["capture"]["write_ms"]
    trace = wire_contract.timeline(case, snapshot["chars"], instant, write_ms=write_ms)
    for command, outbound, echoes in (
        ("preset_flat", "585a00100100000300010001000112db", [None, "585a00100200000300010001000112dc"]),
        ("lights_on", "585a00100100000300010001000128f1", [
            "585a00100200000300010001000129f3", None, "585a00100200000300010001000128f2",
        ]),
        ("number:leg_massage_level=3", "585a00100100000300010001000126ef", [None] * 3),
    ):
        operations = [
            (index, op) for index, op in enumerate(trace.operations, 1) if op.command == command
        ]
        assert len(operations) == len(echoes)
        first = operations[0][1].at_ms
        for attempt, ((index, op), echo) in enumerate(zip(operations, echoes, strict=True)):
            assert op.kind is False and op.payload == bytes.fromhex(outbound)
            assert op.at_ms == first + attempt * (write_ms + 300)
            replies = [(t, frame) for t, trigger, _, _, frame, _ in trace.device if trigger == index]
            assert replies == ([(op.at_ms + write_ms, echo)] if echo else [])


@pytest.mark.parametrize(
    ("scenario", "prefix"), [("medeli:lumbar", "585a00180200"), ("lace_smart_bed:lumbar", "58")]
)
def test_status_recovers_before_history_is_switched_off(scenario, prefix):
    snapshot = wire_store.load(family="medeli_lace")
    case = snapshot["scenarios"][scenario]
    wire_store.require_full(case, snapshot)
    info = case["info"]
    for delta in ({}, info["second"]):
        commands = case["commands"] | delta.get("commands", {})
        start = commands["history:start"]["at_ms"]
        stop = commands["history:stop"]["at_ms"]
        replies = [
            row for row in wire_contract._stream(info, delta, "device") if start < row[0] < stop
        ]
        cut = next(i for i, row in enumerate(replies) if row[4] == prefix)
        partial, first, rest = replies[cut : cut + 3]
        assert first[0] - partial[0] == 3000
        assert first[1] == rest[1] and first[4] == "58"
        assert rest[4].startswith("5a001b020000030003")
        states = wire_contract._stream(info, delta, "published")
        lights = {t for t, _, _, key, value in states if key == "under_bed_lights_on" and value}
        assert rest[0] in lights
        if scenario == "medeli:lumbar":
            # The command echo interrupts the first report in this session.
            assert len(bytes.fromhex(replies[0][4])) == 17
            late, head, tail = replies[1:4]
            assert late[1] == head[1] == tail[1] and late[4] == "00"
            assert head[4] + tail[4] == "585a00100200000300010001000128f2"
            assert tail[0] in lights
        complete = [
            t
            for t, _, _, _, frame, _ in replies
            if frame[16:20] == "0023" and len(frame) == 2 * int(frame[4:8], 16)
        ]
        assert complete[-1] > rest[0]
        assert [
            (t, value)
            for t, _, _, key, value in states
            if start < t < stop and key == "medeli_lace_snore_minutes"
        ] == [(t, 4) for t in complete]
