"""Each app's own series sets its remote's keys and the lift timing it writes."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.beds.sleep_assistant.smart_life_base import (
    SmartLifeBaseController,
)
from custom_components.adjustable_bed.codec import sleep_assistant as codec
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.profiles import sleep_assistant as app
from custom_components.adjustable_bed.profiles import smart_life_base
from custom_components.adjustable_bed.setup_questions import SETUP_PROFILES
from tests.hold_lease_wire import _tool, virtual_clock
from tests.test_controller_contract import _FactoryCoordinator
from tests.test_sleep_assistant_runtime import LAYOUT, frames, make

SERIES = app.CONF_SLEEP_ASSISTANT_SERIES


@pytest.mark.parametrize(
    ("select", "timing"),
    [
        # Sleep Assist lists 330 Smart at 45 s / 65 and Smart Life Base at 30 s / 60.
        (app.selected, "aa050109002d004108073c3755"),
        (smart_life_base.selected, "aa050109001e003c08073c4b55"),
    ],
)
def test_each_app_reads_its_own_series(select, timing):
    profile = select({const.CONF_BLE_DEVICE_NAME: "KSBT012345678", SERIES: "330 Smart"})
    assert profile.series == "330 Smart"
    assert profile.presets == ("o3", "o4")
    assert profile.controls == {"m1", "m2", "m3", "m4"}
    assert profile.light
    assert profile.calibration is not None
    assert codec.bed_calibration(*profile.calibration).hex() == timing


def test_series_replaces_other_selections_but_not_supplied_bed_values():
    data = {
        SERIES: "4197",
        app.CONF_SLEEP_ASSISTANT_PRESETS: ["o1"],
        app.CONF_SLEEP_ASSISTANT_CONTROLS: ["m7"],
        const.CONF_HAS_LIGHT: True,
        app.CONF_SLEEP_ASSISTANT_LIGHTING: "sleep8",
        app.CONF_SLEEP_ASSISTANT_PARAMETERS: '{"calibration": [1, 2, 3, 4]}',
    }
    profile = app.selected(data)
    # The app's order: One-button sleep takes the first slot.
    assert profile.presets == ("o5", "o3", "o4")
    assert profile.controls == {"m1", "m5", "m6"}
    assert not profile.light and profile.lighting == "none"
    assert profile.calibration == (1, 2, 3, 4)
    assert app.selected({**data, SERIES: app.OTHER_SERIES}).presets == ("o1",)


def test_series_name_picks_the_apps_rgb_light_and_motor_count():
    assert app.selected({SERIES: "4193 RGB"}).lighting == "4193"
    derive = SETUP_PROFILES["sleep_assistant"].derive
    assert derive is not None
    assert derive({SERIES: "Moments Eco Smart Bed"})[const.CONF_MOTOR_COUNT] == 4
    with pytest.raises(ValueError):
        smart_life_base.selected({SERIES: "Moments Eco Smart Bed"})


@pytest.mark.parametrize("bed_type", ["sleep_assistant", const.BED_TYPE_SMART_LIFE_BASE])
def test_setup_asks_the_series_and_keeps_other_for_existing_entries(bed_type):
    profile = SETUP_PROFILES[bed_type]
    questions = {question.key: question for question in profile.questions}
    assert questions[SERIES].default == app.OTHER_SERIES
    choices = questions[SERIES].choices
    assert isinstance(choices, dict)
    assert "Ergo Slim" in choices and app.OTHER_SERIES in choices
    other = {SERIES: app.OTHER_SERIES}
    for key in (app.CONF_SLEEP_ASSISTANT_PRESETS, app.CONF_SLEEP_ASSISTANT_CONTROLS, "has_light"):
        assert questions[key].asked(other)
        assert not questions[key].asked({SERIES: "Ergo Slim"})
    assert questions[app.CONF_SLEEP_ASSISTANT_PARAMETERS].asked({SERIES: "Ergo Slim"})
    name = {const.CONF_BLE_DEVICE_NAME: "KSBT012345678"}
    assert profile.validate is not None and profile.validate({**name, SERIES: "Ergo Slim"}) == {}
    assert profile.validate({**name, SERIES: "Unknown"})
    # Entries saved before the series question keep their own selections.
    legacy = {**name, app.CONF_SLEEP_ASSISTANT_PRESETS: ["o2"]}
    select = app.selected if bed_type == "sleep_assistant" else smart_life_base.selected
    assert select(legacy).presets == ("o2",) and select(legacy).series is None


async def test_smart_life_base_series_writes_its_lift_timing_on_connect():
    tool = _tool()
    coordinator = _FactoryCoordinator()
    coordinator.record_command_trace = Mock()
    coordinator.bed_type = const.BED_TYPE_SMART_LIFE_BASE
    coordinator.entry.data.update(
        {const.CONF_BLE_DEVICE_NAME: "KSBT001020304", SERIES: "Ergo Style"}
    )
    with virtual_clock() as clock:
        recorder = tool.Recorder(clock)
        coordinator.client = client = tool.FakeClient(recorder, LAYOUT, {})
        controller = await create_controller(coordinator, coordinator.bed_type, None, client)
        assert isinstance(controller, SmartLifeBaseController)
        coordinator.controller = controller
        await controller.async_discover_capabilities()
        await controller.async_on_connect(
            SimpleNamespace(async_start_notify=controller.start_notify)
        )
        assert frames(recorder)[:2] == [
            b"7D0E0004030201AB546B",
            bytes.fromhex("aa050109001900320807326455"),
        ]
        assert {"anti_snore_preset", "massage_timer_cycle", "massage_feet_up"} <= (
            controller.available_actions
        )
        assert "light_toggle" not in controller.available_actions


async def test_app_anti_snore_levels_drive_the_sensitivity_select():
    with virtual_clock() as clock:
        _co, controller, _client, recorder = make(clock, profile=app.selected({}))
        await controller.async_discover_capabilities()
        assert controller.controller_select_specs[0].options == ("off", "high", "mid", "low")
        await controller.set_anti_snore("high")
        await controller.set_anti_snore("low")
        assert frames(recorder) == [
            b"7815010000000500001400000000000F0049",
            b"78150300000000000F0000140000000F003D",
        ]
