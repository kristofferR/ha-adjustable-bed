"""SleepMor and 朗乐福 captures, checked against frames the frozen reports list."""

from __future__ import annotations

from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.rmcontrol import build
from scripts.wire_contract import Timeline
from tests.richmat_key_tables import all_off

QKRN, BURM, RNRN = "longlife", "longlife:BURM:w4", "longlife:RNRN:w2"
HNRN, MMRM = "sleepmor", "sleepmor:MMRM:n1"
STOP, STOP_RIGHT = "6e01006edd", "6e01016ede"
ALARMS = "6e2008050100009c"


def capture(sid: str, instant: int = 0) -> tuple[dict, Timeline]:
    snapshot = wire_store.load(family="rmcontrol")
    case = snapshot["scenarios"][sid]
    return case["commands"], wire_contract.timeline(case, snapshot["chars"], instant, write_ms=7)


def sent(stream: Timeline, command: str) -> list[str]:
    return [op.payload.hex() for op in stream.operations if op.command == command and op.payload]


def replies(stream: Timeline, command: str) -> list[str]:
    return [
        frame for _at, trigger, kind, _, frame, _ in stream.device
        if kind == "notify" and stream.operations[trigger - 1].command == command
    ]


@pytest.mark.parametrize("instant", [0, 1])
def test_startup_follows_the_settings_page_and_the_clock(instant):
    clock = [
        ["6e200c080201695735a5003f", "6e200d080301380102030405ee"],
        ["6e200c0802016a57eef00549", "6e200d08030138071002133843"],
    ][instant]
    _, stream = capture(HNRN, instant)
    assert sent(stream, "connect") == [
        "6e02010071", *clock, "6e2008060300009f", "6e08010178", "6e0a000179", ALARMS,
    ]
    assert replies(stream, "connect") == [
        "6e201306030200484a2d31323334353637380f", "6e09010078", "6e0e00037f",
    ]
    _, stream = capture(BURM, instant)
    assert sent(stream, "connect") == ["6e02010071", *clock, "6e08010178", "6e0a000179"]
    _, stream = capture(MMRM, instant)
    assert sent(stream, "connect") == ["00", "01", "01"]


@pytest.mark.parametrize(
    ("sid", "key", "stop"),
    [(QKRN, "6e01002493", STOP), (BURM, "6e01012494", STOP_RIGHT), (MMRM, "35", "6e")],
)
def test_a_renewed_hold_repeats_until_it_expires_or_stops(sid, key, stop):
    _, stream = capture(sid)
    assert sent(stream, "lease:expire") == [key] * 19 + [stop]
    # MMRM has codes of its own on this box, so Stop cannot press all off there.
    pressed = [stop] if sid == MMRM else [all_off(stop), stop]
    if sid == BURM:  # Both sides had a position, so the bed's Stop ends the left one too.
        pressed = [all_off(STOP), STOP, *pressed]
    assert sent(stream, "lease:stop") == [key] * 13 + [stop, *pressed]


def test_each_gesture_ends_as_its_button_does():
    _, stream = capture(QKRN)
    assert sent(stream, "preset_flat") == ["6e010031a0", STOP]
    assert sent(stream, "memory_recall_1") == ["6e01002e9d"]
    assert sent(stream, "memory_program_1") == ["6e01002b9a"]
    assert sent(stream, "button:richmat_remote_music_pause_play") == ["6e0100d746", STOP]
    # HNRN's flat button is a held one.
    _, stream = capture(HNRN)
    assert sent(stream, "preset_flat") == ["6e010031a0"] * 9 + [STOP]
    assert sent(stream, "set_synchro_on") == ["6e0100bc2b"]
    # The app gives the light a motor's key on Nordic, so the light is refused.
    commands, stream = capture(MMRM)
    assert not sent(stream, "lights_toggle") and commands["lights_toggle"]["status"] == "error"
    assert sent(stream, "cover:head_and_foot_open") == ["36"] * 9 + ["6e"]


def test_repeat_and_special_alarms_are_stored_listed_and_deleted():
    _, stream = capture(QKRN)
    once, special, light = (
        "6e200d050101020006052e01de",
        "6e201105010103000723ff830101000259",
        "6e201105010104001600ff2100000101e2",
    )
    assert sent(stream, "alarm:once") == [once, ALARMS]
    assert sent(stream, "alarm:special") == [special, ALARMS]
    assert sent(stream, "alarm:light_only") == [light, ALARMS]
    listed = [
        "6e200d050102020006052e01df",
        "6e20110501020300 0723ff83010100025a".replace(" ", ""),
        "6e20110501020400 1600ff2100000101e3".replace(" ", ""),
    ]
    assert replies(stream, "alarm:readback") == listed
    assert sent(stream, "alarm:delete") == ["6e200805020103a1", ALARMS]
    assert replies(stream, "alarm:delete") == [listed[0], listed[2]]


def test_one_shot_alarm_side_and_light_page():
    _, stream = capture(BURM)
    assert replies(stream, "alarm:set") == ["6e07010177"]
    assert sent(stream, "alarm:set")[1] == "6e060159ce"
    assert sent(stream, "alarm:cancel") == ["6e05000073", "6e06000074"]
    assert replies(stream, "alarm:cancel") == ["6e07010278"]
    assert sent(stream, "both:save") == ["6e01022b9c"]
    assert sent(stream, "lights_off") == ["6e010075e4"]
    commands, stream = capture(RNRN)
    assert commands["light_color"]["intended"] == "RNRN's light page has eight fixed colors"
    assert sent(stream, "light:orange") == ["6e0cffff786e0da50020"]
    assert sent(stream, "light:4h") == ["6e0b3840f1"]


def test_anti_snore_settings_read_back_what_was_written():
    commands, stream = capture(HNRN)
    assert sent(stream, "snore:count") == ["6e200a060501010009ae"]
    assert replies(stream, "snore:readback") == ["6e20090601020000a0", "6e200a060502000109af"]
    assert sent(stream, "fault:link_loss") == ["6e01002493"]
    assert commands["fault:link_loss"]["error"] == "BedNotConnectedError"


def test_the_bed_refuses_another_buttons_gesture():
    scenario, layout = wire_inputs.case(BURM)
    recipe = build(Route("longlife", "BURM", "renamed", layout, scenario.entry_data))
    assert recipe is not None
    assert build(Route("longlife", "HNRN", "renamed", layout, scenario.entry_data)) is None
    bed, notify = recipe.bed, Mock()
    tx, rx = next(iter(layout["services"].values()))

    def write(ms: int, frame: str) -> None:
        bed.respond("write", tx, bytes.fromhex(frame), ms, notify)

    bed.respond("subscribe", rx, b"", 0, notify)
    with pytest.raises(ValueError, match="startup"):
        write(0, "6e08010178")
    recipe.bed.startup.clear()
    write(100, "6e01012494")
    with pytest.raises(ValueError, match="every 100 ms"):
        write(250, "6e01012494")
    with pytest.raises(ValueError, match="before STOP"):
        write(300, "6e01012595")
    with pytest.raises(ValueError, match="wrong side"):
        write(300, STOP)
    write(300, STOP_RIGHT)
    with pytest.raises(ValueError, match="no key 46"):
        write(400, "6e010046b5")
    # RMControl puts the length first; these apps never do.
    with pytest.raises(ValueError, match="never sends"):
        write(400, "6e2008050100009c")
