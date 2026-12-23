"""LACLOUD Pharaoh at both replay instants, and the receiver's own checks."""

import pytest

from scripts import wire_beds, wire_contract, wire_inputs, wire_store
from tests.lacloud_pharaoh_vectors import (
    ALARM_OFF,
    ALARM_READ,
    ALARMS,
    CLOCKS,
    END_REPORT,
    KEYS,
    STOP,
)

BED = "lacloud_pharaoh"
WRITE = "0000ffe9-0000-1000-8000-00805f9b34fb"
NOTIFY = "0000ffe4-0000-1000-8000-00805f9b34fb"
CLOCK = CLOCKS["2026-12-23T13:41:30"]


@pytest.mark.parametrize("instant", (0, 1))
def test_the_remote_sets_the_clock_releases_holds_and_answers_reports(instant):
    snapshot = wire_store.load(family=BED)
    run = wire_contract.timeline(snapshot["scenarios"][BED], snapshot["chars"], instant)
    writes = [op for op in run.operations if op.kind is False]
    frames = [op.payload.hex() for op in writes]
    assert writes[0].payload.startswith(b"\xe7\x80\x01")
    fixed = {*KEYS.values(), STOP, ALARM_READ, ALARM_OFF, *ALARMS.values(), END_REPORT}
    assert {frame for frame in frames if not frame.startswith("e78001")} == fixed
    for command, end in (("lease:expire", 2000), ("lease:stop", 2050)):
        held = [op for op in writes if op.command == command]
        refreshes = [op for op in held if op.payload.hex() == KEYS["back_down"]]
        assert [op.at_ms - held[0].at_ms for op in refreshes] == list(range(0, end, 120))
        released = held[len(refreshes):]
        assert {op.payload.hex() for op in released} == {STOP}
        # An acknowledgement may hold back the first key for 7 ms.
        assert abs(released[0].at_ms - held[0].at_ms - end) <= 10
    # Every report is acknowledged at once.
    reports = [row[0] for row in run.device if row[3] == NOTIFY]
    assert reports and frames.count(END_REPORT) == len(reports)
    shown = [row[4] for row in run.published if row[3] == "lacloud_pharaoh_alarm_time"]
    assert shown[0] == "06:45" and {"07:30", "22:05"} <= set(shown) and shown[-1] is None


def _bed():
    scenario, layout = wire_inputs.case(BED)
    recipe = wire_beds.create(BED, None, BED, layout, scenario.entry_data)
    assert recipe is not None
    replies: list[str] = []

    def write(frame: str, at: int = 0) -> None:
        recipe.bed.respond(
            "write", WRITE, bytes.fromhex(frame), at, lambda _, data: replies.append(data.hex())
        )

    return recipe.bed, write, replies


def test_the_receiver_reports_its_clock_and_stored_alarm():
    bed, write, replies = _bed()
    write(CLOCK)
    assert replies == []  # Nothing listens yet.
    bed.respond("subscribe", NOTIFY, b"", 0, lambda *_: None)
    alarm = ALARMS[7, 30, "memory_1"]
    for frame in (CLOCK, alarm, ALARM_READ):
        write(frame)
        write(END_REPORT)
    assert replies == [CLOCK, alarm, alarm]


@pytest.mark.parametrize("frames", [
    [END_REPORT],  # nothing was reported
    [KEYS["back_up"], KEYS["back_up"]],  # refreshed without the 120 ms pause
    [KEYS["back_up"], KEYS["legs_up"]],  # two motors at once
    [KEYS["back_up"], KEYS["flat"]],  # the motor was never released
    [KEYS["breathing_comfort"]] * 2,  # repeated without the 50 ms pause
    ["e6fe16000000000005"],  # a release with a key's trailing zero
    ["e6fe160100000004"],  # a key without it
    [CLOCK[:-2] + "a3"],
    [ALARMS[7, 30, "memory_1"].replace("ff10", "8110").replace("5b", "d9")],  # not every day
])
def test_the_receiver_refuses_what_the_app_never_sends(frames):
    _, write, _ = _bed()
    for frame in frames[:-1]:
        write(frame)
    with pytest.raises(ValueError):
        write(frames[-1])


@pytest.mark.parametrize("key", ["back_up", "breathing_comfort"])
def test_the_receiver_notices_an_unfinished_key(key):
    bed, write, _ = _bed()
    write(KEYS[key])
    with pytest.raises(ValueError):
        bed.respond("before", "-", b"", 0, lambda *_: None)
