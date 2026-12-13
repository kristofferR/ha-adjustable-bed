"""eShine P1 source vectors from the accepted 1.1.8 report repair 002."""

from __future__ import annotations

import asyncio
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_store
from scripts import wire_snapshot as wire
from scripts.wire_beds.eshine_okin import Eshine

TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"


def test_report_vectors_and_receiver_state_follow_queries_and_time() -> None:
    bed = Eshine("eshine_e5000")
    notify = Mock()

    def write(hex_data: str, ms: int = 0) -> None:
        bed.respond("write", TX, bytes.fromhex(hex_data), ms, notify)

    with pytest.raises(ValueError, match="subscription"):
        write("00b0")
    bed.respond("subscribe", RX, b"", 0, notify)
    write("05020000010000")
    notify.assert_not_called()
    write("00b0")
    # MASSAGE-TIME-600 and MASSAGE-TIME-599. The receiver counts seconds.
    notify.assert_called_with(RX, bytes.fromhex("a50b0e0002580203010000000001"))
    write("00b0", 1000)
    notify.assert_called_with(RX, bytes.fromhex("a50b0e0002570203010000000001"))
    with pytest.raises(ValueError, match="disabled wave"):
        write("05021000000000", 600000)
    write("07050108061e000101", 600010)
    write("00c0", 600210)
    # ALARM-PARSE-ON
    notify.assert_called_with(RX, bytes.fromhex("a50c0e000108061e0001"))
    with pytest.raises(ValueError, match="one-day"):
        write("07050308061e000101", 600220)
    with pytest.raises(ValueError, match="weekday"):
        write("07041a0b03030e2f09", 600230)


def test_all_products_release_and_use_local_alarm_days_at_both_instants() -> None:
    data = wire_store.load(family="eshine_okin")
    for sid, case in data["scenarios"].items():
        wire_store.require_full(case)
        if sid == "eshine_okin":
            assert wire_contract.verified_selection_refusal(case)
            continue
        for instant, mask in enumerate((0x40, 0x10)):  # next Saturday and same Thursday
            operations = wire_contract.timeline(case, data["chars"], instant).operations
            assert operations[0].kind == "notify" and operations[0].characteristic == RX
            assert all(op.kind is False and op.characteristic == TX for op in operations[1:])
            for end, count, release in (("expire", 7, [2200]), ("stop", 5, [1575, 1782])):
                held = [op for op in operations if op.command == f"lease:{end}"]
                assert [(op.at_ms - held[0].at_ms, op.payload.hex()) for op in held] == [
                    *((n * 307, "05020000400000") for n in range(count)),
                    *((ms, "05020000000000") for ms in release),
                ]
            alarm = [op for op in operations if op.command == "probe:alarm_zero_g"]
            packet = bytes.fromhex("0705") + bytes([mask]) + bytes.fromhex("010300000101")
            assert [op.payload for op in alarm] == [packet, b"\x00\xc0"] * 2
            assert [op.at_ms - alarm[0].at_ms for op in alarm] == [0, 207, 214, 421]


def test_disabled_and_enabled_wave_paths_and_changed_status(monkeypatch) -> None:
    data = wire_store.load(family="eshine_okin")
    sid = "eshine_okin:eshine_e5000"
    case = data["scenarios"][sid]
    commands = case["commands"]
    assert commands["massage_mode_step"]["intended"] and not commands["massage_mode_step"]["writes"]
    assert commands["probe:active_wave"]["writes"][0][3] == "05021000000000"
    assert any(
        key == "eshine_okin_massage_data" and value and value["wave"] == 2 and value["enabled"]
        for _, _, _, key, value in case["info"]["published"]
    )
    forbidden = Mock(side_effect=AssertionError("used a capture model"))
    monkeypatch.setattr(wire, "capture_client", forbidden)
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire.replay(data, require_full=True)) == {}
        # Toggle just the reported light before the first command.
        event = case["info"]["device"][0]
        assert event[4].endswith("01")
        event[4] = event[4][:-2] + "00"
        assert sid in runner.run(wire.replay(data, [sid], require_full=True))
    forbidden.assert_not_called()
