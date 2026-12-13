"""Emons 1.0.4 P1 wire examples from FRAME, POSITION, ALARM and SLEEP."""

from collections import defaultdict
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds.emons import Emons

_WRITER = "518effe9-7e41-9710-0214-00adf8a7e5e8"
_RELEASE = "1d5c550000000e23"
_BACK_UP = "1d5c55000000db56"
_THIRD_UP = "1d5c550000002011"
_ABOVE_NOON_ALARM = "1d5c8ba3415d0cae"  # Tue/Sat/Sun at 18:37, vibration 2.


@pytest.mark.parametrize("sid", ["emons", "emons:m1", "emons:m2"])
def test_p1_layouts_release_clock_and_alarm(sid: str) -> None:
    snapshot = wire_store.load(family="emons")
    case = snapshot["scenarios"][sid]
    wire_store.require_full(case)
    model = case["info"]["setup"]["protocol_variant"]
    third = "cover:both_open" if model == "m2" else "head_up"
    for instant in (0, 1):
        timeline = wire_contract.timeline(case, snapshot["chars"], instant)
        assert timeline.device == []
        grouped: dict[str, list[wire_contract.Operation]] = defaultdict(list)
        for op in timeline.operations:
            assert (op.characteristic, op.kind) == (_WRITER, False)
            grouped[op.command].append(op)
        frames = {label: [op.payload.hex() for op in ops] for label, ops in grouped.items()}
        rows = {**case["commands"], **(case["info"]["second"]["commands"] if instant else {})}
        assert rows["connect"]["status"] == rows["disconnect"]["status"] == "no_writes"
        assert frames["back_up"] == frames["stop:back_open"] == [_BACK_UP, _RELEASE]
        assert frames["legs_up"] == ["1d5c5500000054dd", _RELEASE]
        assert frames[third] == [_THIRD_UP, _RELEASE]
        assert grouped["back_up"][1].at_ms - grouped["back_up"][0].at_ms == 250
        for end, elapsed in (("expire", 2000), ("stop", 1375)):
            name = f"lease:{end}"
            row = rows[name]
            assert row["call"]["move"]["action"] == "timed_move"
            assert (row["call"]["duration_ms"], row["call"]["renew_after_ms"]) == (1250, 750)
            assert (row["ended_ms"], row["before_release"]) == (elapsed, 1)
            start, release = grouped[name]
            assert release.at_ms - start.at_ms == elapsed
            assert frames[name] == ["1d5c550000002c05", _RELEASE]
        rejected = {
            "feet_up": "independent foot movement",
            "feet_down": "independent foot movement",
        }
        if model == "m2":
            rejected.update(head_up="head_up", head_down="head_down")
        if model == "m0":
            rejected["massage_all_0"] = "massage intensity"
        assert {label for label, row in rows.items() if row.get("intended")} == rejected.keys()
        for label, detail in rejected.items():
            assert rows[label]["error"] == "ServiceValidationError"
            assert rows[label]["detail"] == f"Contract Test Bed does not support {detail}."
            assert label not in frames

        # Friday 03:04:08 UTC, Thursday 02:19:59 Kathmandu. M2 has two fewer taps.
        clock = ("1d5ca704002b2888", "1d5ca7080020cfe8")
        if model == "m2":
            clock = ("1d5ca704002b2789", "1d5ca7080020cee9")
        assert frames["sync_clock"] == [clock[instant]]
        for option, packet in (("30", "1d5cdf0000070898"), ("35", "1d5cdf000008346b")):
            # HA labels these by their actual durations; the APK swaps the labels.
            sleep_clock, duration = grouped[f"select:emons_sleep_timer={option}"]
            assert sleep_clock.payload[2] == 0xA7 and duration.at_ms - sleep_clock.at_ms == 7
            assert duration.payload.hex() == packet
        state = [(kind, key, value) for _, _, kind, key, value in timeline.published]
        assert ("state", "emons_sleep_timer", "35") in state
        assert all(kind == "state" for kind, _, _ in state)
        if model == "m0":
            assert case["info"]["time_controls"] == ["clock", "alarm"]
            # The clock precedes each alarm; the absolute local alarm time stays fixed.
            alarm_clock = ("1d5ca704002b3779", "1d5ca7080020ded9")[instant]
            for alarm, packet in (
                ("massage", _ABOVE_NOON_ALARM),
                ("memory_a", "1d5c8ba30859c433"),
                ("memory_b", "1d5c8ba310a8c0e0"),  # Exactly noon has no PM bit.
                ("off", "1d5c8b00200000db"),
            ):
                assert frames[f"alarm:{alarm}"] == [alarm_clock, packet]
            assert frames["massage_all_1"] == ["1d5c550000001a17"]
            assert frames["switch:emons_massage=on"] == [
                "1d5c5500000091a0", "1d5c550000001a17", "1d5c550000007cb5", "1d5c55000000c170",
            ]
            assert frames["button:emons_stop_alarm"] == ["1d5c5500000083ae", "1d5c55000000cb66"]
            assert ("state", "massage_all_intensity", 3) in state
            assert ("state", "massage_active", False) in state
        else:
            assert case["info"]["time_controls"] == ["clock"]
            assert not any(label.startswith("alarm:") for label in frames)
            assert all(key == "emons_sleep_timer" for _, key, _ in state)


@pytest.mark.parametrize("model", ["m0", "m1", "m2"])
def test_app_clock_alarm_order_and_stateful_release(model: str) -> None:
    bed = Emons(model)
    notify = Mock()

    def write(packet: str, at_ms: int) -> None:
        assert bed.respond("write", _WRITER, bytes.fromhex(packet), at_ms, notify) == b""

    # Report vector alarm-5, a stored Thursday alarm at 12:30 for Memory A.
    # The app submits the saved schedule on all three layouts at discovery.
    with pytest.raises(ValueError, match="preceding clock"):
        write("1d5c8b880907085b", 0)
    write("1d5ca704009d86b8", 0)
    write("1d5c8b880907085b", 7)
    assert bed.clock == (4, 40326)
    assert bed.alarm is not None
    assert (bed.alarm.enabled, bed.alarm.weekdays, bed.alarm.action_bit, bed.alarm.seconds) == (
        True, (3,), 0x08, 45_000,
    )

    write(_THIRD_UP, 20)
    write("1d5c5500000083ae", 100)  # Valid preset cancel cannot release manual movement.
    with pytest.raises(ValueError, match="preceding release"):
        write(_BACK_UP, 120)
    write(_RELEASE, 270)
    write("1d5c5500000042ef", 280)  # Save Memory A.
    write("1d5c5500000053de", 287)  # Flat.
    assert all(position == 0 for position in bed.pose.values())
    write("1d5c55000000230e", 294)
    assert bed.pose == ({"back": 250, "legs": 250} if model == "m2" else {
        "back": 0, "legs": 0, "head": 250,
    })
    assert bed.motion is None
    notify.assert_not_called()


async def test_response_only_characteristic_refuses_the_selected_bed() -> None:
    scenario, layout = wire_inputs.case("emons")
    positive = await wire_snapshot.capture_scenario(scenario, layout)
    assert positive["commands"]["back_up"]["writes"][0][3] == _BACK_UP
    layout["properties"][_WRITER] = ["write"]
    refused = await wire_snapshot.capture_scenario(scenario, layout)
    connect = refused["commands"]["connect"]
    assert connect["error"] == "BedNotConnectedError"
    assert connect["detail"] == (
        "Home Assistant needs the confirmed Emons Bluetooth address, its advertised service, "
        "and one live write-without-response characteristic."
    )
    assert not connect["writes"] and not refused["device"]
