"""DANDY HOME VERSION_6 vectors, readback and release at both instants."""

from __future__ import annotations

from datetime import datetime
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds.dandy_home import DandyHome

TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
QUERY = "e28003009a"
CLEAR = "ed80030000000000000000000000008f"
REPEAT = "ed80030625aa110000000000000000a9"  # Corrected Mon/Wed/Fri M3 vector.
STOP = "05020000000000"


async def test_motion_only_writer_keeps_the_original_unacknowledged_stop_burst() -> None:
    # The alarm-capable fixture adds an acknowledged recovery STOP. The
    # original movement-only GATT table admits all three writes without it.
    scenario = wire_inputs.Scenario(
        "dandy_home", "dandy_home",
        entry_data={"dandy_home_confirmed_address": "AA:BB:CC:DD:EE:FF"},
        startup=["async_discover_capabilities", "async_on_connect:none"],
    )
    layout = {
        "services": {"6e400001-b5a3-f393-e0a9-e50e24dcca9e": [TX]},
        "properties": {TX: ["write-without-response"]},
    }
    case = await wire_snapshot.capture_scenario(scenario, layout)
    assert case["commands"]["back_up"]["writes"] == [
        [0, TX, False, "05020000000100", 1, 0],
        [300, TX, False, STOP, 2, 60],
        [450, TX, False, STOP, 1, 0],
    ]
    clock = case["commands"]["sync_clock"]
    assert clock["error"] == "ServiceValidationError" and not clock["writes"]
    assert clock["detail"].endswith("does not support alarm status for this receiver.")


def test_receiver_applies_valid_writes_and_rejects_corrupt_input() -> None:
    bed, notify = DandyHome(), Mock()

    def send(packet: str) -> None:
        bed.respond("write", TX, bytes.fromhex(packet), 0, notify)

    bed.respond("subscribe", RX, b"", 0, notify)
    send("05020000000500")  # Combined main back and legs.
    assert bed.motion == 5
    send("05020000000400")  # Partial release leaves only legs moving.
    with pytest.raises(ValueError, match="active movement"):
        send(QUERY)
    assert bed.motion == 4
    send(STOP)
    assert bed.motion == 0
    notify.assert_not_called()

    send(QUERY)
    notify.assert_called_once_with(RX, bytes.fromhex(CLEAR))
    send("e780017e0b02060708f7")  # Frozen 2026-12-02 06:07:08 vector.
    assert bed.clock == datetime(2026, 12, 2, 6, 7, 8)
    send(REPEAT)
    assert notify.call_count == 1  # Updates produce a notification only on readback.
    with pytest.raises(ValueError, match="checksum"):
        send(REPEAT[:-2] + "a8")
    send(QUERY)
    notify.assert_called_with(RX, bytes.fromhex(REPEAT))
    send(CLEAR)
    send(QUERY)
    notify.assert_called_with(RX, bytes.fromhex(CLEAR))


@pytest.mark.parametrize(("instant", "clocks", "once", "weekday"), [
    # Friday in UTC and Thursday in Kathmandu at the second instant.
    (0, ("e780017e00020304050b", "e780017e000203041ff1", "e780017e00020305000f", "e780017e00020305040b"),
     "ed80030625200e000000000000000036", 0x20),
    (1, ("e780017e0610021338b6", "e780017e0610021416d7", "e780017e0610021433ba", "e780017e0610021437b6"),
     "ed80030625100e000000000000000046", 0x10),
])
def test_alarm_status_and_local_time_writes(instant: int, clocks: tuple[str, ...], once: str, weekday: int) -> None:
    data = wire_store.load(family="dandy_home")
    case = data["scenarios"]["dandy_home"]
    timeline = wire_contract.timeline(case, data["chars"], instant)

    def writes(name: str) -> list[wire_contract.Operation]:
        writes = [op for op in timeline.operations if op.command == name and not isinstance(op.kind, str)]
        assert all(op.characteristic == TX and op.kind is True for op in writes)
        return writes

    def packets(name: str) -> list[str]:
        return [op.payload.hex() for op in writes(name)]

    assert packets("connect") == [QUERY, clocks[0]]
    assert packets("sync_clock") == [QUERY, clocks[1]]
    assert packets("button:dandy_home_alarm_status_refresh") == [QUERY]
    for name, packet, clock_packet in (("alarm:once", once, clocks[2]), ("alarm:repeat", REPEAT, clocks[3])):
        transaction = writes(name)
        assert [op.payload.hex() for op in transaction] == [QUERY, clock_packet, packet, packet, QUERY]
        _, clock, first, repeat, verify = transaction
        assert first.at_ms - clock.at_ms == repeat.at_ms - first.at_ms == 307
        assert verify.at_ms - repeat.at_ms == 2707
    assert packets("alarm:clear") == [QUERY, CLEAR, CLEAR, QUERY]

    assert [event[4] for event in timeline.device] == [CLEAR] * 4 + [once, once, REPEAT, REPEAT, CLEAR]
    for _, trigger, kind, uuid, _, _ in timeline.device:
        request = timeline.operations[trigger - 1]
        assert (kind, uuid) == ("notify", RX)
        assert (request.characteristic, request.kind, request.payload.hex()) == (TX, True, QUERY)
    assert [(kind, key, state) for _, _, kind, key, state in timeline.published] == [
        ("diagnostic", "alarm_status", {
            "day_mask": days, "position_code": code, "secondary_data_present": False, "time": time,
        })
        for days, code, time in ((0, None, None), (0, None, None), (weekday, 14, "06:37"),
                                 (0xAA, 17, "06:37"), (0, None, None))
    ]


def test_timed_leases_keep_moving_until_expiry_and_stop() -> None:
    data = wire_store.load(family="dandy_home")
    case = data["scenarios"]["dandy_home"]
    wire_store.require_full(case)
    for instant in (0, 1):
        operations = wire_contract.timeline(case, data["chars"], instant).operations
        for end, elapsed, count in (("expire", 2000, 7), ("stop", 1375, 5)):
            name = f"lease:{end}"
            row = case["commands"][name]
            assert (row["ended_ms"], row["before_release"]) == (elapsed, count)
            held = [op for op in operations if op.command == name]
            burst_starts = [elapsed] if end == "expire" else [elapsed, 1532]
            assert [(op.at_ms - held[0].at_ms, op.characteristic, op.kind, op.payload.hex()) for op in held] == [
                *((300 * tick, TX, False, "05020000000200") for tick in range(count)),
                *((start + offset, TX, offset == 150, STOP)
                  for start in burst_starts for offset in (0, 60, 150)),
            ]
