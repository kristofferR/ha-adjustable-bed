"""Literal transmit and receive examples from Auto Pilot 2.0, build 9."""

import pytest

from custom_components.adjustable_bed.codec import auto_pilot_2 as w
from custom_components.adjustable_bed.profiles import auto_pilot_2 as app
from tests import auto_pilot_2_vectors as v


def test_clock_and_profiles():
    assert w.clock(67305985, -3600) == v.T001
    assert w.clock(4294967295, 19800) == v.T002
    left, right = w.metrics(70, 175), w.metrics(80, 180)
    assert w.paired(191, left, left) == v.T005
    assert w.paired(175, right, left) == v.T006
    assert w.paired(175, bytes(4), left) == v.T007
    assert w.individual(207, 2, w.metrics(70.05, 175), 36, True) == v.T008
    assert w.individual(175, 1, right, 40, False) == v.T009
    assert w.chambers(175, list(range(7))) == v.T010
    assert w.chambers(207, [6] * 12) == v.T011
    assert w.pressures(2, 30, 2000) == v.T012
    assert w.pressures(1, 10) == v.T013
    assert w.pressures(0, 5) == v.T014
    assert w.pressures(1, 5) == v.T102
    assert w.STOP_PRESSURES == v.T015
    assert w.ACCELEROMETERS == v.T016
    assert app.Firmware().prepare(0) == v.T017
    assert app.Firmware("0.1.5").prepare(1) == v.T018


def test_firmness():
    for build, frames in (
        (13, (v.T019, v.T020, v.T021, v.T022, v.T023, v.T024)),
        (14, (v.T025, v.T026, v.T027, v.T028, v.T029, v.T030)),
    ):
        fw = app.Firmware(f"0.1.{build}")
        levels = [app.level(name, None) for name in app.LEVELS]
        levels.append(app.level("soft", dict.fromkeys(app.LEVELS, 99)))
        assert tuple(fw.apply(2, row) for row in levels) == frames
    assert app.Firmware("0.1.15").apply(1, [1, 2, 3, 4]) == v.T031
    assert app.Firmware("0.1.14").apply(0, [1] * 4) == v.T103
    assert w.fine(0, -10, 10) == v.T032
    assert w.fine(1, 5, -5) == v.T033
    assert w.firmness(2, 1, bytes(8)) == v.T034


def test_stores_and_timed_programs():
    for side, start in enumerate((35, 50, 65)):
        expected = [getattr(v, f"T{i:03}") for i in range(start, start + 15)]
        assert [
            app.Firmware("0.1.14").store(side, 0),
            app.Firmware("0.1.5").store(side, 1),
            app.Firmware("0.1.13").store(side, 2),
            app.Firmware("0.1.14").store(side, 2),
            w.heater(5, 5),
            *(
                frame
                for i in range(3)
                for frame in (w.vibration(side, 5, i, 6), w.massage(side, 5, i))
            ),
            w.heater(0, 5),
            *(w.vibration(side, 0, i, 6) for i in range(3)),
        ] == expected
    assert w.massage(0, 0, 2) == v.T080
    assert w.heater(0, 6) == v.T104


def test_channels():
    assert w.revision(v.R081) == ("0.1.14", "-")
    assert w.revision(v.R082) == ("1.2.5", "5.3")
    assert w.revision(v.R083) == ("0.0.49", "12")
    assert w.pressure(v.R084) == w.Pressure(1, 25, (1, 256, 10, 20), 22, 100)
    assert w.pressure(v.R085) == w.Pressure(0, 25, (1, 2, 3, 4), 22, 100)
    assert w.pressure(v.R085[:-1]) is None
    assert w.status(v.R086, True) == w.Status(
        (), (2, 4), (1, 3), (-2, 6), (True, True), (True, True), (True, True)
    )
    assert w.status(v.R087, False) == w.Status(
        tuple(range(1, 13)), None, None, (10, 0), (True, False), (True, True), (True, False)
    )
    assert w.bcg(v.R088) == w.Reading(1, 1, 2, 3, 4, 5, 6, 1, 8, 9, 10)
    assert w.bcg(v.R089) is None
    assert w.calibration_reply(v.R090)
    assert w.legacy_progress(v.R091, 0) == 54
    assert w.legacy_progress(v.R092, 54) == 100
    assert w.legacy_progress(v.R093, 0) == -1
    assert w.serial_data(v.R100, 8) == b"\x01"
    assert w.serial_data(v.R101, 8) is None


@pytest.mark.parametrize(
    ("frame", "mode", "kind", "expected"),
    (
        (v.R094, 8, 4, w.Event(0, False, None, 0)),
        (v.R095, 8, 7, w.Event(1, True, 4, 1)),
        (v.R096, 8, 6, w.Event(2, False, 1, 0.4)),
        (v.R097, 0, 0, w.Event(2, True, None, 1)),
        (v.R098, 8, 5, w.Event(0, True)),
        (v.R099, 8, 6, w.Event(1, False, -1, 0)),
        (v.R105, 8, 7, w.Event(2, True)),
        (v.R106, 8, 7, w.Event(0, True)),
        (v.R107, 8, 7, w.Event(0, True, None, 1)),
        (v.R108, 8, 7, w.Event(0, True, None, 1)),
        (v.R109, 8, 7, w.Event(0, True, None, 1)),
        (v.R110, 8, 7, w.Event(1, False)),
        (v.R111, 8, 7, w.Event(0, True, 4, 1)),
        (v.R112, 8, 1, w.Event(2, True, 5, 1)),
        (v.R113, 8, 7, w.Event(0, False, None, 0)),
        (v.R114, 8, 7, w.Event(2, True)),
    ),
)
def test_serial(frame, mode, kind, expected):
    body = w.serial_data(frame, 165)
    assert body is not None and w.event(body, mode, kind) == expected
