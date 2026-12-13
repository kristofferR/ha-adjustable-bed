"""Independent Lunio Smart+ 1.0.4 vectors and leased motion on six routes."""

from datetime import datetime
from unittest.mock import Mock

import pytest
from freezegun import freeze_time

from scripts import wire_contract, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.luniosmart import LunioSmart, build
from scripts.wire_inputs import Scenario

NORDIC = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
NORDIC_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
NORDIC_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
W1 = "0000fee9-0000-1000-8000-00805f9b34fb"
W1_TX = "d44bc439-abfd-45a2-b575-925416129600"
W1_RX = "d44bc439-abfd-45a2-b575-925416129601"
RELEASE = "6e01006edd"


def test_receiver_checks_clock_motion_and_release() -> None:
    bed, notify = LunioSmart(NORDIC_TX, NORDIC_RX, b"\x00"), Mock()

    def send(packet: str) -> None:
        bed.respond("write", NORDIC_TX, bytes.fromhex(packet), 0, notify)

    with pytest.raises(ValueError, match="startup query"):
        send("6e02010071")  # Other transport's valid query.
    send("00")
    with pytest.raises(ValueError, match=r"invalid Lunio Smart\+ clock"):
        send("6e01002493")  # A valid key cannot substitute for the startup clock.
    send("6e200d080301380b110c223861")  # Frozen V-clock-2.
    assert bed.clock == datetime(2026, 11, 17, 12, 34, 56)

    send("6e01002493")
    send("6e01002493")
    assert bed.active_key == 0x24
    with pytest.raises(ValueError, match="checksum"):
        send("6e01006edc")
    with pytest.raises(ValueError, match="was not released"):
        send("6e01002594")  # Opposite direction while the first is still held.
    assert bed.active_key == 0x24
    send(RELEASE)
    assert bed.active_key is None
    with pytest.raises(ValueError, match=r"unknown Lunio Smart\+ key"):
        send("6e01002897")  # Correct checksum, key absent from the fixed UI.
    send("6e01002b9a")
    assert bed.active_key == 0x2B
    send(RELEASE)
    assert bed.active_key is None
    notify.assert_not_called()  # There is no documented request/reply association.


async def test_mixed_services_select_writer_notify_and_query_independently() -> None:
    # E-A004's later writerless S2 still determines the query. Giving its
    # write UUID only WNR makes it ineligible to write but eligible to notify.
    layout = {
        "services": {NORDIC: [NORDIC_TX], W1: [W1_TX, W1_RX]},
        "properties": {NORDIC_TX: ["write"], W1_TX: ["write-without-response", "notify"], W1_RX: ["notify"]},
    }
    scenario = Scenario("luniosmart:S5", "luniosmart", entry_data={"motor_count": 2})
    with freeze_time(wire_snapshot.FROZEN_NOW, real_asyncio=True) as frozen:
        case = await wire_snapshot.capture_scenario(scenario, layout, frozen)
    assert case["receiver"] == "model"
    assert case["commands"]["connect"]["writes"] == [
        [0, W1_TX, "notify", "", 1, 0],
        [100, NORDIC_TX, True, "6e02010071", 1, 0],
        [207, NORDIC_TX, True, "6e200d080301380102030405ee", 1, 0],
    ]
    assert case["device"] and all(event[3] == W1_TX for event in case["device"])

    writerless = {**layout, "services": {W1: [W1_TX, W1_RX]}}
    assert build(Route("luniosmart", None, "luniosmart:S1", writerless, {})) is None


@pytest.mark.parametrize(("sid", "tx", "rx", "query", "response"), [
    ("luniosmart", W1_TX, W1_RX, "6e02010071", False),
    ("luniosmart:S1", NORDIC_TX, NORDIC_RX, "00", False),
    ("luniosmart:S3", "d44bc439-abfd-45a2-b575-925416129622",
     "d44bc439-abfd-45a2-b575-925416129611", "6e02010071", False),
    ("luniosmart:S4", "0000ffe2-0000-1000-8000-00805f9b34fb",
     "0000ffe1-0000-1000-8000-00805f9b34fb", "6e02010071", False),
    ("luniosmart:S5", "0000fff2-0000-1000-8000-00805f9b34fb",
     "0000fff1-0000-1000-8000-00805f9b34fb", "6e02010071", False),
    ("luniosmart:S6", "00000002-3c17-d293-8e48-14fe2e4da212",
     "00000003-3c17-d293-8e48-14fe2e4da212", "6e02010071", True),
])
@pytest.mark.parametrize(("instant", "clock"), [
    (0, "6e200d080301380102030405ee"),  # 2026-01-02 03:04:05 UTC.
    (1, "6e200d08030138071002133843"),  # 2026-07-16 02:19:56 Kathmandu.
])
def test_startup_observations_and_lease_release(
    sid: str, tx: str, rx: str, query: str, response: bool, instant: int, clock: str,
) -> None:
    data = wire_store.load(family="luniosmart")
    case = data["scenarios"][sid]
    timeline = wire_contract.timeline(case, data["chars"], instant)
    assert [(op.at_ms, op.characteristic, op.kind, op.payload.hex())
            for op in timeline.operations if op.command == "connect"] == [
        (0, rx, "notify", ""), (100, tx, response, query), (207, tx, response, clock),
    ]

    assert [(trigger, kind, uuid, frame) for _, trigger, kind, uuid, frame, _ in timeline.device[:6]] == [
        (1, "notify", rx, "6e20"),
        ("before:head_up", "notify", rx, "0903010200019e6e200a01030302632f33"),
        ("before:head_up", "notify", rx, "6e200a01030201ff44e3"),
        ("before:head_up", "notify", rx, "6e200a010302"),
        (9, "notify", rx, "01ff44e2"),
        (9, "notify", rx, "6e200a01030201ff44e2"),
    ]
    assert timeline.device[1][0] - timeline.device[0][0] < 500
    assert timeline.device[4][0] - timeline.device[3][0] > 500
    first = {"deviceWhiteLedStatusEvent": True, "deviceVersionOneMotorAngleEvent": {"position": 2, "angle": 47}}
    last = {**first, "deviceVersionOneMotorAngleEvent": {"position": 1, "angle": 68}}
    assert [row[1:] for row in timeline.published[:6]] == [
        [ordinal, "diagnostic", "observations", value]
        for ordinal, value in enumerate([{}, first, first, first, first, last], 1)
    ]

    for end, elapsed, count, releases in (("expire", 2000, 19, (2100,)), ("stop", 1375, 13, (1475, 1582))):
        name = f"lease:{end}"
        row = case["commands"][name]
        assert (row["ended_ms"], row["before_release"]) == (elapsed, count)
        ops = [op for op in timeline.operations if op.command == name]
        assert [(op.at_ms - ops[0].at_ms, op.characteristic, op.kind, op.payload.hex()) for op in ops] == [
            *((107 * tick, tx, response, "6e01002594") for tick in range(count)),
            *((offset, tx, response, RELEASE) for offset in releases),
        ]
        samples = [
            event[4]["deviceVersionOneMotorAngleEvent"]
            for incoming, event in zip(timeline.device[6:], timeline.published[6:], strict=True)
            if timeline.operations[incoming[1] - 1].command == name
        ]
        assert len(samples) == (4 if end == "expire" else 2)
        assert all(point["position"] == 1 for point in samples)
        assert [point["angle"] for point in samples] == [
            samples[0]["angle"] - i for i in range(len(samples))
        ]
