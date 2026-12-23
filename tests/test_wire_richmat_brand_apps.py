"""Captures of the four brand apps, checked against frames their frozen reports list."""

from __future__ import annotations

from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.rmcontrol import build
from scripts.wire_contract import Timeline

STOP, STOP_RIGHT, ALARMS = "6e01006edd", "6e01016ede", "6e2008050100009c"
MENUS = ["6e08010178", "6e0a000179", "6e15010185"]


def capture(sid: str, instant: int = 0) -> Timeline:
    snapshot = wire_store.load(family="rmcontrol")
    return wire_contract.timeline(
        snapshot["scenarios"][sid], snapshot["chars"], instant, write_ms=7
    )


def sent(stream: Timeline, command: str) -> list[str]:
    return [op.payload.hex() for op in stream.operations if op.command == command and op.payload]


def replies(stream: Timeline, command: str) -> list[str]:
    return [
        frame for _at, trigger, kind, _, frame, _ in stream.device
        if kind == "notify" and stream.operations[trigger - 1].command == command
    ]


@pytest.mark.parametrize("instant", [0, 1])
def test_the_clock_is_set_where_each_app_sets_it(instant):
    # The third frame is a second later: these two apps wait before their questions.
    zone, calendar, later = [
        ["6e200c080201695735a5003f", "6e200d080301380102030405ee", "6e200d080301380102030406ef"],
        ["6e200c0802016a57eef00549", "6e200d08030138071002133843", "6e200d08030138071002133944"],
    ][instant]
    expected = {
        "nisco_base": [*MENUS, later, "6e200e0804014e5843443435306f", ALARMS],
        "nisco_base:LUMBAR5:w4": [*MENUS, "6e20080102000099", "6e200e0804016c756d6261723561"],
        "perdormire": [*MENUS, later, ALARMS],
        "velocity_sleep": [zone, calendar, *MENUS[:2], ALARMS],
        "position_beds": [zone, calendar, *MENUS[:2]],
    }
    for sid, frames in expected.items():
        assert sent(capture(sid, instant), "connect") == ["6e02010071", *frames], sid
    assert sent(capture("nisco_base:BASEPLUS:n1", instant), "connect") == ["00", *["01"] * 3, later]


@pytest.mark.parametrize(
    ("sid", "key", "stop"),
    [
        ("nisco_base", "6e01002493", STOP),
        ("nisco_base:BNLP500SH:w2", "6e01012494", STOP_RIGHT),
        ("nisco_base:BASEPLUS:n1", "24", "6e"),
        ("velocity_sleep", "6e01012494", STOP_RIGHT),
        ("perdormire", "6e01002493", STOP),
        ("position_beds", "6e01002493", STOP),
    ],
)
def test_a_renewed_hold_repeats_until_it_expires_or_stops(sid, key, stop):
    stream = capture(sid)
    assert sent(stream, "lease:expire") == [key] * 19 + [stop]
    # Position Beds has the all-off key, which Stop presses.
    all_off = ["6e010047b6"] if sid == "position_beds" else []
    assert sent(stream, "lease:stop") == [key] * 13 + [stop, *all_off, stop]


def test_the_speaker_and_usb_music_follow_the_reported_state():
    stream = capture("nisco_base")
    assert sent(stream, "switch:richmat_remote_usb_music=on") == ["6e0100d847", "6e0100c433"]
    assert replies(stream, "switch:richmat_remote_usb_music=on") == [
        "6e20090903030001a7", "6e20090904030001a8",
    ]
    assert sent(stream, "switch:richmat_remote_usb_music=off") == ["6e0100c433"]
    assert sent(stream, "speaker:off") == ["6e0100d847"] and sent(stream, "speaker:still_off") == []
    assert sent(stream, "speaker:on") == ["6e0100d847"] and sent(stream, "speaker:next") == ["6e0100d342"]


def test_a_running_motor_moves_the_reported_travel():
    stream = capture("nisco_base:LUMBAR5:w4")
    assert sent(stream, "travel:raise") == ["6e010071e0"] * 7 + [STOP]
    knee = [int.from_bytes(bytes.fromhex(frame)[-3:-1]) for frame in replies(stream, "travel:raise")]
    assert knee == [4, 8, 12, 16, 20, 24, 28, 28]
    assert sent(stream, "travel:read") == ["6e20080102000099"]
    assert len(replies(stream, "travel:read")) == 1


def test_weekly_and_one_shot_alarms():
    stream = capture("nisco_base")
    assert sent(stream, "alarm:weekly") == ["6e200d05010102000723458396", ALARMS]
    assert sent(stream, "alarm:off") == ["6e200d05010102000723458295", ALARMS]
    assert replies(stream, "alarm:readback") == ["6e200d05010202000723458296"]
    assert replies(stream, "alarm:delete") == []
    stream = capture("position_beds")
    assert sent(stream, "alarm:set")[1] == "6e060159ce"
    assert sent(stream, "alarm:cancel") == ["6e05000073", "6e06000074"]
    assert replies(stream, "alarm:cancel") == ["6e07010278"]


def test_the_bed_refuses_what_the_product_does_not_send():
    scenario, layout = wire_inputs.case("nisco_base")
    recipe = build(Route("nisco_base", "NXCD450", "renamed", layout, scenario.entry_data))
    assert recipe is not None
    assert build(Route("nisco_base", "NUP210", "renamed", layout, scenario.entry_data)) is None
    bed, notify = recipe.bed, Mock()
    tx, rx = next(iter(layout["services"].values()))

    def write(ms: int, frame: str) -> None:
        bed.respond("write", tx, bytes.fromhex(frame), ms, notify)

    bed.respond("subscribe", rx, b"", 0, notify)
    with pytest.raises(ValueError, match="startup"):
        write(0, "6e0a000179")
    recipe.bed.startup.clear()
    write(100, "6e01002493")
    with pytest.raises(ValueError, match="every 100 ms"):
        write(250, "6e01002493")
    write(300, STOP)
    for frame, reason in (
        ("6e0100c534", "no key c5"),
        ("6e01012494", "no such side"),
        # The speaker has to be on first.
        ("6e0100c433", "before it switches to USB"),
        # The strip's slider has no 9 minutes, and RMControl's byte order is not this app's.
        ("6e200a040201000009a8", "never sends"),
        ("6e0820050100009c", "never sends"),
    ):
        with pytest.raises(ValueError, match=reason):
            write(400, frame)
