"""SmartBed 2.4.2 report vectors, readback and both lease endings."""

from __future__ import annotations

from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_store
from scripts.wire_beds.smartbed import SmartBed

UART_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
UART_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
FFE_TX = "0000ffe9-0000-1000-8000-00805f9b34fb"
FFE_RX = "0000ffe4-0000-1000-8000-00805f9b34fb"
P5_QUERY_MASSAGE = "2a0000028101ff"


def test_report_frames_apply_only_to_the_addressed_side() -> None:
    bed, notify = SmartBed("cb24_ab", 2), Mock()

    def write(frame: str, char: str = UART_TX) -> None:
        bed.respond("write", char, bytes.fromhex(frame), 0, notify)

    bed.respond("subscribe", UART_RX, b"", 0, notify)
    write("050200000001aa")  # E-P3: head up, A
    write("050200000004bb")  # E-P3: foot up, B
    write("050200000000aa")  # E-P3: STOP still uses A's selector
    assert bed.motion == {0xBB: 4}

    with pytest.raises(ValueError, match="selector"):
        write("050200000000ab")
    with pytest.raises(ValueError, match="characteristic"):
        write("050200000000bb", UART_RX)
    assert bed.motion == {0xBB: 4}
    write("050200000000bb")
    assert not bed.motion
    notify.assert_not_called()

    write("03030202aa")
    write("03030303bb")
    write("00b0")
    # E-V-CB24ABBleDeviceProfile: A head level 2 is 03, B foot level 3 is 06.
    notify.assert_called_once_with(UART_RX, bytes.fromhex("000b00aa0000010300000000000100060000"))


def test_sino_alarm_requires_valid_checksum_and_rtc() -> None:
    bed, notify = SmartBed("cb", 2), Mock()
    bed.respond("subscribe", FFE_RX, b"", 0, notify)

    def write(frame: str, ms: int) -> None:
        bed.respond("write", FFE_TX, bytes.fromhex(frame), ms, notify)

    with pytest.raises(ValueError, match="checksum"):
        write("e780017e00020304050a", 0)
    assert bed.clock is None
    write("e780017e00020304050b", 0)
    # E-P2 complement sum, Mon/Wed/Fri, zero gravity, 06:37 local.
    alarm = "ed80030625aa0d0000000000000000ad"
    with pytest.raises(ValueError, match="at least 300 ms"):
        write(alarm, 299)
    assert not bed.alarms[0].enabled
    write(alarm, 300)
    notify.assert_not_called()
    write("e28003009a", 307)
    notify.assert_called_once_with(FFE_RX, bytes.fromhex("ed80030625aa0d000000000000000000"))


@pytest.mark.parametrize(("route", "clocks", "alarm_frame", "query", "action"), [
    ("cb", ("e780017e00020304050b", "e780017e0610021338b6"),
     "ed80030625aa0d0000000000000000ad", "e28003009a", "zero_g"),
    ("dacheng", ("e780017e00020304050b", "e780017e0610021338b6"),
     "ed80030625aa0d0000000000000000ad", "e28003009a", "zero_g"),
    ("cb24_ab", ("07041a010205030405", "07041a071004021338"),
     "0705aa010625000100", "00c0", "zero_g"),
    # E-P4 uses outgoing BCD and kind 2 for zero gravity. The frozen CB24
    # receive parser treats kind 2 as lounge. A synthetic echo exposes it.
    ("five_motors", ("070426010205030405", "070426071604021956"),
     "0705aa020637000100", "00c0", "lounge"),
    ("cb27new", ("aa00000301071a010205030405", "aa00000301071a071004021338"),
     "aa000003020701aa0101062500", "2a000003810101", "zero_g"),
])
def test_weekday_alarm_bytes_and_readback_at_both_instants(
    route: str, clocks: tuple[str, str], alarm_frame: str, query: str, action: str,
) -> None:
    fixture = wire_store.load(family="smartbed")
    case = fixture["scenarios"][f"smartbed:{route}"]
    for instant, rtc in enumerate(clocks):
        timeline = wire_contract.timeline(case, fixture["chars"], instant)
        writes = [op for op in timeline.operations if op.command == "alarm:weekdays"]
        assert [op.payload.hex() for op in writes] == [rtc, alarm_frame, query]
        assert all(op.characteristic == (FFE_TX if route == "cb" else UART_TX) and op.kind is False
                   for op in writes)
        assert [op.at_ms - writes[0].at_ms for op in writes] == [0, 300, 307]
        # Tie each publication to its query. A local echo before the reply cannot prove readback.
        replies = {}
        for index, (_, trigger, kind, _, payload, *_) in enumerate(timeline.device, 1):
            if kind != "notify" or not isinstance(trigger, int):
                continue
            command = timeline.operations[trigger - 1].command
            if command in {"alarm:weekdays", "alarm:disable"}:
                assert command not in replies
                replies[command] = index
                if command == "alarm:weekdays" and route == "five_motors":
                    # The incoming minute is raw 37 (0x25), unlike the outgoing BCD 0x37.
                    assert payload == "000c0001aa020625000100"
        # Java's signed repeat field stores AA as -86.
        for key, wanted, cleared in (
            ("time", "06:37", "00:00"), ("on", True, False), ("repeat", -86, 0),
            ("action", action, action if route == "five_motors" else None),
        ):
            states = {event: value for _, event, _, field, value in timeline.published
                      if field == f"smartbed_alarm_{key}"}
            assert states[replies["alarm:weekdays"]] == wanted
            assert states[replies["alarm:disable"]] == cleared


@pytest.mark.parametrize("route", ["cb27new", "sonic"])
def test_p5_reads_capabilities_light_and_corrected_massage_arrows(route: str) -> None:
    fixture = wire_store.load(family="smartbed")
    case = fixture["scenarios"][f"smartbed:{route}"]
    # Both a cold start and a restored controller must request current capabilities.
    cached = case["info"]["setup"]["entry_data"].get("capabilities", {}).get("smartbed")
    if route == "sonic":
        assert cached["profile"] == "cb27new" and cached["sonic"] is True
    else:
        assert cached is None
    timeline = wire_contract.timeline(case, fixture["chars"], 0)

    def writes(name: str) -> list[wire_contract.Operation]:
        return [op for op in timeline.operations if op.command == name and op.kind is False]

    config = "2a000005810901ffff00002225124b"
    page_1 = "2a000005810902ffff00002225124b"
    light_query = "2a0000048100"
    assert [op.payload.hex() for op in writes("connect")] == [
        config, light_query, *([page_1] if route == "sonic" else [])
    ]
    on = "aa00000401050201000000ff" if route == "sonic" else "aa0000040105000100000000"
    toggle = writes("lights_toggle")
    assert [op.payload.hex() for op in toggle] == [on, light_query]
    assert toggle[1].at_ms - toggle[0].at_ms == 100

    # The final absolute values are independent AUDIT1-M01 caller vectors.
    for label, seed, final, key, value in (
        ("head_1_up", "50", "51", "massage_head_intensity", 2),
        ("foot_3_down", "56", "55", "massage_foot_intensity", 2),
        ("wave_3_up", "44", "45", "smartbed_wave", 4),
    ):
        actions = writes(f"massage:{label}")
        assert [op.payload.hex() for op in actions] == [
            "2a0000020101" + seed, P5_QUERY_MASSAGE,
            "2a0000020101" + final, P5_QUERY_MASSAGE,
        ]
        assert [op.at_ms - actions[0].at_ms for op in actions] == [0, 200, 207, 407]
        assert (actions[-1].at_ms + 7, key, value) in [
            (at, field, published) for at, _, _, field, published in timeline.published
        ]
    if route == "sonic":
        # E-P5 USB keys never query playback. The subsequent mode readback
        # includes the actual volume, in the high nibble of byte 7.
        audio = writes("sonic:volume_and_tracks")
        assert [op.payload.hex() for op in audio] == [
            "aa0000060402000c", "aa0000060a020005", "aa0000060a020006",
            "aa00000605020001", "2a0000068100",
        ]
        assert any(
            (at, field, state) == (audio[-1].at_ms + 7, "smartbed_sonic_volume", 12)
            for at, _, _, field, state in timeline.published
        )


def test_all_routes_capture_renewal_expiry_and_stop_at_both_instants() -> None:
    fixture = wire_store.load(family="smartbed")
    releases = {
        "cb": "e6fe16000000000005", "dacheng": "e6fe16000000000005",
        "standard": "a55adf00002000", "cb27new": "aa0000010200", "sonic": "aa0000010200",
    }
    head_up = {
        "cb": "e6fe16010000000004", "dacheng": "e6fe16010000000004",
        "standard": "a55ade00002001", "cb27new": "2a000001010401000000", "sonic": "2a000001010401000000",
    }
    assert len(fixture["scenarios"]) == 13
    for sid, case in fixture["scenarios"].items():
        wire_store.require_full(case)
        route = sid.removeprefix("smartbed:")
        stop = releases.get(route, "05020000000000")
        move = head_up.get(route, "05020000000100")
        for instant in (0, 1):
            timeline = wire_contract.timeline(case, fixture["chars"], instant)
            for end, held_ms, count in (("expire", 2000, 7), ("stop", 1375, 5)):
                label = f"lease:{end}"
                row = case["commands"][label]
                assert (row["ended_ms"], row["before_release"]) == (held_ms, count)
                assert row["call"]["renew_after_ms"] == 700
                ops = [op for op in timeline.operations if op.command == label]
                assert [op.at_ms - ops[0].at_ms for op in ops[:count]] == list(range(0, held_ms, 300))
                assert [op.payload.hex() for op in ops[:count]] == [move] * count
                assert [op.payload.hex() for op in ops[count:]] == [stop] * (1 if end == "expire" else 2)
                assert ops[count].at_ms - ops[0].at_ms == held_ms + 100
