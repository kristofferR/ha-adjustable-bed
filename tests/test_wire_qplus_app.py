"""Independent Q-Plus 1.8 vectors, product gates and leased wire exchanges."""

from __future__ import annotations

from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_store
from scripts.wire_beds.qplus_app import QPlus

_FFE_TX = "0000ffe9-0000-1000-8000-00805f9b34fb"
_FFE_RX = "0000ffe4-0000-1000-8000-00805f9b34fb"
_NUS_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_NUS_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_CONTROLS = {
    "H": {"lumbar_up", "lumbar_massage", "massage_mode_1", "music", "light", "tilt_up"},
    "M1": {"lumbar_massage", "music", "light"},
    "M2": {"tilt_up", "anti_snore"},
    "M3": set(),
    "MX": {"mx_memory1", "light", "tilt_up", "anti_snore"},
}


def test_p1_moves_on_elapsed_time_and_an_altered_selector_does_not_stop_it() -> None:
    bed, notify = QPlus("M2", 1, _NUS_TX, _FFE_RX), Mock()

    def send(frame: str, at_ms: int) -> None:
        bed.respond("write", _NUS_TX, bytes.fromhex(frame), at_ms, notify)

    bed.respond("subscribe", _FFE_RX, b"", 0, notify)
    send("e6fe16000000000104", 0)
    send("e6fe16010000000103", 10)  # V02, A head up.
    with pytest.raises(ValueError, match="incorrect A/B selector"):
        send("e6fe16000000000203", 110)  # V03 is a valid B release.
    assert bed.motion == 1
    send("e6fe16000000000104", 210)
    notify.assert_called_with(_FFE_RX, bytes.fromhex("00000067043a0200000000000000ff00"))
    send("e6fe16000000000104", 800)
    assert bed.motion == 0 and bed.pulses == [1127, 570]
    assert notify.call_count == 2


def test_alarm_marker_and_mx_release_have_no_invented_acknowledgement() -> None:
    bed, notify = QPlus("MX", 0, _NUS_TX, _NUS_RX), Mock()

    def send(frame: str, at_ms: int) -> None:
        bed.respond("write", _NUS_TX, bytes.fromhex(frame), at_ms, notify)

    bed.respond("subscribe", _NUS_RX, b"", 0, notify)
    send("00b0", 0)
    notify.reset_mock()
    send("040200001000", 5)  # E10: a single Zero gravity press exists on the MX remote.
    assert bed.held_mask == 0
    send("ed8003071eff1000000000000000005b", 10)  # Corrected V11/V17.
    with pytest.raises(ValueError, match="weekday marker"):
        send("ed8003071e7f100000000000000000db", 20)  # Superseded V11, checksum still valid.
    assert bed.alarms[bytes.fromhex("ed8003")] == (bytes.fromhex("071eff10"),)
    send("040200010000", 30)  # V06, repair-002 confirms the opaque Memory 1 hold.
    send("040200010000", 130)
    assert (bed.held_mask, bed.motion) == (0x10000, 0)
    send("00b0", 245)  # A status query cannot refresh a held key.
    with pytest.raises(ValueError, match="without a zero mask"):
        send("040200000000", 280)
    send("00b0", 320)
    assert bed.held_mask == 0
    notify.assert_not_called()
    send("040200000200", 700)
    send("00b0", 1300)
    # E14/V15: 600 seconds is the 10-minute status, not a position pair.
    notify.assert_called_once_with(_NUS_RX, bytes.fromhex("a50b0d02580000000000000000000000"))


def test_product_controls_and_both_lease_endings() -> None:
    fixture = wire_store.load(family="qplus_app")
    assert set(fixture["scenarios"]) == {
        "qplus_app",
        "qplus_app:H",
        "qplus_app:M1",
        "qplus_app:M3",
        "qplus_app:MX",
        "qplus_app:both",
        "qplus_app:side_a",
        "qplus_app:side_b",
    }
    for case in fixture["scenarios"].values():
        setup = case["info"]["setup"]
        product = setup["entry_data"]["product_type"]
        mx = product == "MX"
        commands = case["commands"]
        keys = set().union(*_CONTROLS.values())
        assert {key for key in keys if f"button:{key}" in commands} == _CONTROLS[product]
        assert not any(name.startswith(("memory_recall_", "memory_program_")) for name in commands)
        assert commands["sync_clock"]["intended"].startswith("E15:")
        if mx:
            assert case["info"]["gaps"] == ["mx:zero_g"]
            assert commands["mx:zero_g"]["status"] == "unsupported"
            assert not commands["mx:zero_g"].get("intended")
        else:
            wire_store.require_full(case)

        move, zero = {
            "side_a": ("e6fe16010000000103", "e6fe16000000000104"),
            "side_b": ("e6fe16010000000202", "e6fe16000000000203"),
        }.get(setup["protocol_variant"], ("e5fe160100000005", "e5fe160000000006"))
        if mx:
            move = "040200010000"
        for instant in (0, 1):
            timeline = wire_contract.timeline(case, fixture["chars"], instant)
            for ending, boundary, count in (("expire", 2000, 19), ("stop", 1375, 13)):
                name = f"lease:{ending}"
                row = commands[name]
                assert (row["ended_ms"], row["before_release"]) == (boundary, count)
                assert row["call"]["renew_after_ms"] == 700
                assert row["call"]["move"]["args"][0] == ("mx_memory1" if mx else "head_up")
                ops = [op for op in timeline.operations if op.command == name]
                assert all(op.kind is (not mx) for op in ops)
                assert all(
                    op.characteristic == (_FFE_TX if product == "M1" else _NUS_TX) for op in ops
                )
                assert [op.payload.hex() for op in ops[:count]] == [move] * count
                assert [op.at_ms - ops[0].at_ms for op in ops[:count]] == list(
                    range(0, boundary, 107)
                )
                # P1 sends a side-specific zero. P2 stops its opaque refresh and
                # queries at +300/+600/+900, plus 7 ms per completed ATT write.
                # The lease helper invokes global STOP after cleanup.
                cleanups = 1 if ending == "expire" else 2
                assert [op.payload.hex() for op in ops[count:]] == (
                    ["00b0"] * (3 * cleanups) if mx else [zero] * cleanups
                )
                assert [op.at_ms - ops[0].at_ms for op in ops[count:]] == (
                    [boundary + 300 + 307 * i for i in range(3 * cleanups)]
                    if mx
                    else [boundary + 7 * i for i in range(cleanups)]
                )
                back = [
                    value
                    for at, _, _, key, value in timeline.published
                    if key == "back" and ops[0].at_ms <= at <= ops[-1].at_ms + 7
                ]
                if mx:
                    assert not back
                else:
                    assert len(back) >= 3 and back[-1] > back[0]


def test_enabled_alarm_tables_have_exact_local_time_bytes_at_both_instants() -> None:
    fixture = wire_store.load(family="qplus_app")
    for case in fixture["scenarios"].values():
        assert case["info"]["time_controls"] == ["alarm"]
        for instant, delay in enumerate(
            (
                "ed80020419371000000000000000002c",  # 03:04:05 UTC to 07:30 local: 04:25:55.
                "ed8002050a041000000000000000006d",  # 02:19:56 Kathmandu to 07:30: 05:10:04.
            )
        ):
            timeline = wire_contract.timeline(case, fixture["chars"], instant)
            alarm_ops = [op for op in timeline.operations if op.command.startswith("alarm:")]
            assert [op.payload.hex() for op in alarm_ops] == [
                "ed8003071eff1000000000000000005b",  # V11, all seven days, wake vibration.
                "ed80030000000000000000000000008f",  # Changing table clears weekly.
                delay,
                "ed800200000000000000000000000090",  # Disable clears delay.
            ]
            assert alarm_ops[2].at_ms - alarm_ops[1].at_ms == 507  # E20, plus 7 ms ATT.
            assert not any(
                isinstance(trigger, int) and timeline.operations[trigger - 1] in alarm_ops
                for _, trigger, *_ in timeline.device
            )
            dismiss = [op for op in timeline.operations if op.command == "stop_wake_routine"]
            assert [op.payload.hex() for op in dismiss] == ["e180049a"] * 4
            assert [op.at_ms - dismiss[0].at_ms for op in dismiss] == [0, 207, 414, 621]
