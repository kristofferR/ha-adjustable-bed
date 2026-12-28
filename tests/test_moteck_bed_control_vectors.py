"""The Moteck Bed Control codec and profile reproduce every frozen frame byte for byte."""

import pytest

from custom_components.adjustable_bed.codec import moteck_bed_control as codec
from custom_components.adjustable_bed.codec.moteck_bed_control import PositionAction, Step
from custom_components.adjustable_bed.profiles import moteck_bed_control as app
from tests import moteck_bed_control_vectors as v


def test_every_key_is_a_frozen_frame():
    def pair(build):
        return tuple(build(side).hex() for side in (1, 2))

    def motors(remote, side):
        return {
            key: tuple(motor.frame(up=up, side=side).hex() for up in (True, False))
            for key, motor in app.REMOTES[remote].motors.items()
        }

    assert codec.SETUP.hex() == v.SETUP
    assert pair(codec.stop) == v.STOP
    assert pair(codec.light_trigger) == v.LIGHT
    assert {remote: motors(remote, 1) for remote in app.REMOTES} == v.MOTORS
    assert motors("t1", 2) == v.MOTORS_BED_2
    for action, frames in (
        (PositionAction.RECALL, v.RECALL), (PositionAction.SAVE, v.SAVE), (PositionAction.RESET, v.RESET),
    ):
        assert frames == {
            name: pair(lambda side, name=name, action=action: codec.position(app.POSITIONS[name], action, side))
            for name in frames
        }
    assert [*v.RECALL] == [*app.POSITIONS] and [*v.SAVE] == [*v.RESET] == [*app.POSITION_NAMES]
    for key, frames in {**v.STEPS_T1, **{key: (frame,) for key, frame in v.STEPS.items()}}.items():
        head, legs = app.STEPS[key.replace("foot", "legs")]
        assert pair(lambda side, head=head, legs=legs: codec.massage(head, legs, side))[: len(frames)] == frames
    assert pair(lambda side: codec.massage(Step.OFF, Step.OFF, side)) == v.MASSAGE_OFF
    assert {
        minutes: pair(lambda side, minutes=minutes: codec.massage_time(minutes, side))
        for minutes in app.MASSAGE_MINUTES
    } == v.TIME
    assert {
        wave: pair(lambda side, wave=wave: codec.wave(int(wave), side)) for wave in app.WAVES
    } == v.WAVE


@pytest.mark.parametrize(("position", "massage", "level", "minutes", "light", "frame"), v.ROUTINES)
def test_routines(position, massage, level, minutes, light, frame):
    built = app.routine(position=position, massage=massage, level=level, minutes=minutes, light=light)
    assert built.hex() == frame


@pytest.mark.parametrize(("data", "expected"), v.REPORTS)
def test_reports(data, expected):
    report = codec.parse_report(bytes.fromhex(data))
    assert (report and (report.in_sync, *report.massage)) == expected
