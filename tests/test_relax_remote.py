"""RMT-Relax, CHEERS Z series and GERBRSI against the frozen tables of their reports."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from bleak.exc import BleakError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed.alarm import AlarmRequest
from custom_components.adjustable_bed.bed_traits import DeviceKind, bed_traits
from custom_components.adjustable_bed.beds.relax_remote import controller as bed
from custom_components.adjustable_bed.codec import cheerssleep as carrier
from custom_components.adjustable_bed.codec import easyctrl
from custom_components.adjustable_bed.codec import relax_remote as codec
from custom_components.adjustable_bed.const import (
    CONF_BED_TYPE,
    CONF_HAS_MASSAGE,
    CONF_MOTOR_COUNT,
    CONF_PROTOCOL_VARIANT,
    DOMAIN,
    VARIANT_AUTO,
)
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.detection import detect_bed_type_detailed, detect_new_bed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.profile_recommendations import recommend_profile
from custom_components.adjustable_bed.profiles import relax_remote as app
from custom_components.adjustable_bed.state_keys import UNDER_BED_LIGHTS_ON, UNDER_BED_LIGHTS_RGB
from tests.error_helpers import raises_key
from tests.hold_lease_wire import virtual_clock
from tests.test_cheerssleep import frames
from tests.test_cheerssleep import make as cheers_make

REPORTS = json.loads((Path(__file__).parent / "fixtures/relax_remote.json").read_text())
ADDRESS = "AA:BB:CC:DD:EE:98"
MODELS = [(kind, int(number)) for kind, report in REPORTS.items() for number in report["models"]]


def make(bed_type, number, *, properties=("write-without-response",)):
    _, coordinator = cheers_make(45)
    service = coordinator.client.services[0]
    service.get_characteristic(carrier.WRITE).properties = list(properties)
    model = app.MODELS[bed_type][number]
    controller = bed.RelaxRemoteController(coordinator, model)
    coordinator.controller = controller
    return controller, coordinator


def advertisement(*company_ids, name="Motion"):
    from bleak.backends.device import BLEDevice
    from bleak.backends.scanner import AdvertisementData
    from homeassistant.components.bluetooth import BluetoothServiceInfoBleak

    data = AdvertisementData(
        local_name=name,
        manufacturer_data=dict.fromkeys(company_ids, b"\x01\x02\x03"),
        service_data={},
        service_uuids=[carrier.SERVICE],
        tx_power=None,
        rssi=-50,
        platform_data=(),
    )
    return BluetoothServiceInfoBleak.from_scan(
        "test", BLEDevice(ADDRESS, name, {}), data, 0, True
    )


async def timeline(coordinator, action):
    """Run ``action`` on virtual time and return each frame with its offset in ms."""
    sent = []
    with virtual_clock():
        loop = asyncio.get_running_loop()
        start = loop.time()
        coordinator.client.write_gatt_char.side_effect = lambda _char, data, **_kw: sent.append(
            (round((loop.time() - start) * 1000), data.hex())
        )
        await action()
    return sent


# The reports' own literals and tables


@pytest.mark.parametrize("bed_type", REPORTS)
def test_the_shared_encoder_reproduces_every_frozen_frame(bed_type):
    for row in REPORTS[bed_type]["vectors"]:
        literals = row[2] if isinstance(row[2], list) else [row[2]]
        for literal in map(bytes.fromhex, literals):
            assert carrier.p1(
                literal[0],
                literal[1],
                int.from_bytes(literal[2:4], "little"),
                int.from_bytes(literal[4:], "little"),
            ) == literal


@pytest.mark.parametrize(("bed_type", "number"), MODELS)
def test_model_tables_match_the_report(bed_type, number):
    frozen = REPORTS[bed_type]["models"][str(number)]
    model = app.MODELS[bed_type][number]
    page = model.page
    codes = {(code, 0) for code in page.presets.values()}
    codes |= {(c, 0) for c in (*app.MEMORY_RECALL[: page.memory], *app.MEMORY_SAVE[: page.memory])}
    codes |= set() if page.taps else {(app.FLAT, 0)}
    if page.massage:
        codes.add((app.MASSAGE_OFF, 0))
    for zone, modes in page.massage.items():
        times = [m * 60 for m in app.MASSAGE_MINUTES] if page.timed_massage else [0]
        codes |= {(mode, time) for mode in modes for time in times}
        if page.timed_massage:
            codes |= {(app.MASSAGE_FORCE[zone], force) for force in app.MASSAGE_FORCES}
    if page.heat:
        codes |= {(code, 0) for code in (*page.heat, app.HEAT_OFF)}
    if page.light == "button":
        codes.add((app.LIGHT_COLOR, 0))
    elif page.light == "color":
        codes |= {(app.LIGHT_COLOR, 0xFFFFFF80), (app.LIGHT_OFF, 0)}
    expected = {tuple(code) if isinstance(code, list) else (code, 0) for code in frozen["codes"]}
    expected.discard((app.STOP, 0))  # GERBRSI's Next button; Stop sends it here.
    assert codes == expected
    assert [[a.up, a.down, a.stop] for a in model.axes] == frozen["axes"]
    assert model.name == frozen["name"]
    assert model.light_settings == (frozen.get("led", False) or page.light == "color")
    assert model.password == frozen.get("password", False)
    assert model.clocks == frozen.get("clocks", False)


def test_the_tables_hold_every_reported_model_and_no_other():
    assert {kind: set(models) for kind, models in app.MODELS.items()} == {
        kind: {int(number) for number in report["models"]} for kind, report in REPORTS.items()
    }
    assert [len(models) for models in app.MODELS.values()] == [58, 50, 65]


@pytest.mark.parametrize(("bed_type", "number"), MODELS)
async def test_setup_builds_every_model_with_its_motors(hass, bed_type, number):
    from custom_components.adjustable_bed.setup_questions import setup_profile

    profile = setup_profile(bed_type)
    assert profile is not None and profile.seed is not None and profile.derive is not None
    data = profile.seed(hass, {CONF_BED_TYPE: bed_type, "address": ADDRESS}, advertisement(number))
    assert data[CONF_PROTOCOL_VARIANT] == str(number)
    model = app.MODELS[bed_type][number]
    settings = profile.derive(data)
    assert settings[CONF_MOTOR_COUNT] == model.motor_count
    assert settings[CONF_HAS_MASSAGE] == bool(model.page.massage)
    _, coordinator = cheers_make(45)
    controller = await create_controller(coordinator, bed_type, str(number), coordinator.client)
    assert isinstance(controller, bed.RelaxRemoteController)
    assert [spec.key for spec in controller.motor_control_specs] == [a.key for a in model.axes]
    kind = DeviceKind.SEAT if number >= 1000 else DeviceKind.BED
    assert bed_traits(bed_type, str(number)).kind is kind


@pytest.mark.parametrize("variant", [None, VARIANT_AUTO, "999", "2001"])
async def test_an_unlisted_model_is_never_guessed(variant):
    _, coordinator = cheers_make(45)
    with raises_key("relax_remote_model"):
        await create_controller(coordinator, "gerbrsi", variant, coordinator.client)


# Discovery and setup


@pytest.mark.parametrize(
    ("company_ids", "apps"),
    [
        ((2,), ["rmt_relax", "cheers_relax", "gerbrsi"]),
        ((61,), ["rmt_relax"]),
        ((22,), ["rmt_relax", "cheers_relax"]),
        ((100,), ["gerbrsi"]),
        ((1003,), ["gerbrsi"]),
        # The apps read only the lowest company ID.
        ((45, 100), []),
        ((9999,), []),
        ((), []),
    ],
)
def test_a_new_bed_is_asked_which_app_runs_it(company_ids, apps):
    result = detect_new_bed(advertisement(*company_ids))
    offered = [choice for choice in result.ambiguous_types or () if choice in app.MODELS]
    assert offered == apps
    if apps:
        assert result.confidence <= 0.5


@pytest.mark.parametrize("company_id", sorted(app.NOT_BEDS))
def test_curtains_and_the_airer_are_not_offered_as_beds(company_id):
    assert detect_new_bed(advertisement(company_id)).bed_type is None


@pytest.mark.parametrize("company_id", [2, 14, 100])
def test_beds_already_set_up_are_reviewed_as_before(company_id):
    info = advertisement(company_id)
    reviewed = detect_bed_type_detailed(info)
    assert not set(app.MODELS).intersection(
        (reviewed.bed_type, *(reviewed.ambiguous_types or ()))
    )
    review = recommend_profile({CONF_BED_TYPE: "remacro", "address": ADDRESS}, info, {})
    assert review is None or not set(app.MODELS).intersection(review.choices)


@pytest.mark.parametrize(("bed_type", "number"), [("rmt_relax", 14), ("gerbrsi", 100)])
def test_a_bed_on_its_chosen_app_is_not_asked_to_change(bed_type, number):
    data = {CONF_BED_TYPE: bed_type, CONF_PROTOCOL_VARIANT: str(number), "address": ADDRESS}
    assert recommend_profile(data, advertisement(number), {}) is None


@pytest.mark.parametrize(
    ("bed_type", "company_id", "chosen"), [("gerbrsi", 1003, None), ("rmt_relax", 45, "14")]
)
async def test_the_setup_form_starts_on_the_advertised_model(hass, bed_type, company_id, chosen):
    from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow

    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    flow._manual_data = {CONF_BED_TYPE: bed_type, "address": ADDRESS, "name": "Motion"}
    flow._discovery_info = advertisement(company_id)
    form = await flow.async_step_profile_questions()
    assert form["step_id"] == "profile_questions"
    flow._async_finish_family_route = AsyncMock(return_value={})
    await flow.async_step_profile_questions(
        {CONF_PROTOCOL_VARIANT: chosen or str(company_id)}
    )
    model = app.MODELS[bed_type][int(chosen or company_id)]
    assert flow._manual_data[CONF_PROTOCOL_VARIANT] == str(model.number)
    assert flow._manual_data[CONF_MOTOR_COUNT] == model.motor_count


@pytest.mark.parametrize(
    ("saved", "advertised", "model"),
    [
        ({CONF_BED_TYPE: "rmt_relax", CONF_PROTOCOL_VARIANT: "16"}, 14, "16"),
        ({CONF_BED_TYPE: "remacro"}, 16, "16"),
        ({CONF_BED_TYPE: "remacro"}, 9999, None),
        ({CONF_BED_TYPE: "remacro"}, None, None),
    ],
)
async def test_the_right_bed_of_a_pair_keeps_its_own_model(
    hass, monkeypatch, saved, advertised, model
):
    from custom_components.adjustable_bed import config_flow

    right = {**saved, "address": ADDRESS, "name": "Right"}
    info = advertisement(advertised) if advertised else None
    monkeypatch.setattr(
        config_flow.bluetooth, "async_last_service_info", lambda *_args, **_kwargs: info
    )
    flow = config_flow.AdjustableBedConfigFlow()
    flow.hass = hass
    flow._pair_saved = {"left": {CONF_BED_TYPE: "remacro"}, "right": right}
    staged = flow._staged_right_side(
        {CONF_BED_TYPE: "rmt_relax", CONF_PROTOCOL_VARIANT: "6", CONF_MOTOR_COUNT: 3}
    )
    # Without its own model the right bed is set up apart from the left one.
    assert staged.get(CONF_PROTOCOL_VARIANT) == model
    if model:
        assert staged[CONF_MOTOR_COUNT] == 1


async def test_a_discovered_sofa_is_set_up_with_its_model(hass):
    from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
    from tests.form_helpers import form_answers, select_options

    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    flow._async_transport_note = AsyncMock(return_value="")
    result = await flow.async_step_bluetooth(advertisement(1003))
    assert result["step_id"] == "bluetooth_disambiguate"
    assert select_options(result, "bed_type_choice")["gerbrsi"] == "GERBRSI (博蕊斯) app"
    result = await flow.async_step_bluetooth_disambiguate({"bed_type_choice": "gerbrsi"})
    result = await flow.async_step_bluetooth_confirm({CONF_BED_TYPE: "gerbrsi"})
    assert result["step_id"] == "profile_questions"
    answers = form_answers(result)
    assert "(1003)" in answers[CONF_PROTOCOL_VARIANT]  # The picker answers by label.
    result = await flow.async_step_profile_questions(answers)
    assert result["step_id"] == "finish_settings"
    data = flow._manual_data
    assert data[CONF_BED_TYPE] == "gerbrsi" and data[CONF_PROTOCOL_VARIANT] == "1003"
    assert data[CONF_MOTOR_COUNT] == 2 and data[CONF_HAS_MASSAGE] is True


# Press and release, one rule per app


async def test_rmt_relax_sends_one_press_and_one_stop_120_ms_after_release():
    controller, coordinator = make("rmt_relax", 6)
    await controller.start_notify()
    assert await timeline(coordinator, lambda: controller.move_axis("head", True, 500)) == [
        (0, "0101090100000000"),
        (620, "0201080100000000"),
    ]


@pytest.mark.parametrize(
    ("number", "key", "up", "literals"),
    [
        (2, "back", True, "V22"),
        (2, "back", False, "V23"),
        (4, "feet", True, "V24"),
        (10, "neck", False, "V27"),
        (9, "waist", True, "V28"),
        (11, "all_motors", True, "V30"),
        (11, "back", True, "V31"),
        (12, "neck", True, "V33"),
        (11, "back", False, "V34"),
    ],
)
async def test_cheers_relax_repeats_a_press_and_releases_like_its_screen(number, key, up, literals):
    controller, coordinator = make("cheers_relax", number)
    await controller.start_notify()
    sent = await timeline(coordinator, lambda: controller.move_axis(key, up, 200))
    frozen = next(row[2] for row in REPORTS["cheers_relax"]["vectors"] if row[0] == literals)
    assert [frame for _, frame in sent] == frozen
    release = [320] if len(frozen) == 3 else [200, 220, 240]
    assert [at for at, _ in sent] == [0, 100, *release]


async def test_gerbrsi_sends_one_press_and_three_stops_of_the_same_motor():
    controller, coordinator = make("gerbrsi", 112)
    await controller.start_notify()
    assert await timeline(coordinator, lambda: controller.move_axis("middle", False, 700)) == [
        (0, "02010e0100000000"),
        (700, "03010c0100000000"),
        (720, "04010c0100000000"),
        (740, "05010c0100000000"),
    ]
    coordinator.client.start_notify.assert_not_awaited()


async def test_serials_follow_each_app_across_taps_holds_and_settings():
    controller, coordinator = make("cheers_relax", 2)
    await controller.start_notify()

    async def flat_back_memory():
        await controller.preset_flat()
        await controller.move_axis("back", True, 200)
        await controller.preset_memory(1)

    sent = [frame for _, frame in await timeline(coordinator, flat_back_memory)]
    assert sent == [
        "0101110100000000",
        *["0301010100000000"] * 2,
        *["0401010000000000"] * 3,
        "0401110300000000",
    ]
    counters = codec.Counters()
    assert [
        frame.hex()
        for frame in (
            counters.control(0x101),
            counters.control(0x100),
            counters.setting(app.LIGHT_TIME, 30),
            counters.control(app.LIGHT_SAVE, 0xFFFFFFC8),
        )
    ] == REPORTS["rmt_relax"]["sequence"]


async def test_a_separate_stop_never_repeats_the_last_release_serial():
    controller, coordinator = make("cheers_relax", 2)
    await controller.start_notify()

    async def release_then_stop():
        await controller.move_axis("back", True, 100)
        await controller.stop_all()

    sent = [frame for _, frame in await timeline(coordinator, release_then_stop)]
    assert sent[1:] == [*["0301010000000000"] * 3, *["0401010000000000"] * 3]


@pytest.mark.parametrize(("bed_type", "stops"), [("rmt_relax", 1), ("cheers_relax", 3), ("gerbrsi", 3)])
@pytest.mark.parametrize("by_task", [False, True])
async def test_a_cancelled_hold_still_releases(bed_type, stops, by_task):
    controller, coordinator = make(bed_type, 2)
    await controller.start_notify()
    task = asyncio.current_task()

    def cancel(*_args, **_kwargs):
        if coordinator.client.write_gatt_char.call_count == 1:
            task.cancel() if by_task else coordinator.cancel_command.set()

    coordinator.client.write_gatt_char.side_effect = cancel
    with virtual_clock(), pytest.raises(asyncio.CancelledError):
        await controller.move_axis("feet", True, 5000)
    task.uncancel()
    sent = frames(coordinator)
    stop = "0100" if bed_type == "cheers_relax" else "0401"
    assert [frame[4:8] for frame in sent] == ["0501", *[stop] * stops]


@pytest.mark.parametrize("bed_type", ["rmt_relax", "gerbrsi"])
async def test_a_stop_lost_with_its_link_is_reported_and_never_sent_late(bed_type):
    controller, coordinator = make(bed_type, 2)
    await controller.start_notify()

    async def replace(*_args, **_kwargs):
        controller.on_disconnect()
        await controller.start_notify()

    coordinator.client.write_gatt_char.side_effect = replace
    with virtual_clock(), pytest.raises(BedNotConnectedError):
        await controller.move_axis("feet", True, 300)
    assert len(frames(coordinator)) == 1


@pytest.mark.parametrize("bed_type", list(app.MODELS))
async def test_an_explicit_stop_that_sends_nothing_is_reported(bed_type):
    controller, coordinator = make(bed_type, 2)
    await controller.start_notify()
    # The link goes after the call starts, before its first STOP.
    asyncio.get_running_loop().call_soon(controller.on_disconnect)
    with virtual_clock(), pytest.raises(BedNotConnectedError):
        await controller.move_back_stop()
    assert not frames(coordinator)


# Memory


@pytest.mark.parametrize("bed_type", list(app.MODELS))
async def test_a_memory_save_needs_confirmation(bed_type):
    controller, coordinator = make(bed_type, 2)
    await controller.start_notify()
    with raises_key("button_confirmation_required"):
        await controller.program_memory(1)
    assert not frames(coordinator)
    for slot in (1, 2):
        await controller.program_memory_confirmed(slot)
    with pytest.raises(ValueError):
        await controller.program_memory_confirmed(3)
    assert [frame[2:] for frame in frames(coordinator)] == ["01100300000000", "01120300000000"]
    saves = [s for s in controller.controller_button_specs if s.key.startswith("program_memory_")]
    assert [s.key for s in saves] == ["program_memory_1", "program_memory_2"]
    assert all(s.requires_confirmation and s.enforce_confirmation for s in saves)


async def test_the_save_action_asks_before_overwriting_a_memory(
    hass, mock_coordinator_connected, enable_custom_integrations, mock_bleak_client
):
    _, device = await loaded_bed(hass, mock_bleak_client, "gerbrsi", "2")

    async def save(**confirmation):
        await hass.services.async_call(
            DOMAIN, "save_preset", {"device_id": device, "preset": 1, **confirmation}, blocking=True
        )
        return [c.args[1].hex() for c in mock_bleak_client.write_gatt_char.await_args_list]

    with raises_key("button_confirmation_required"):
        await save()
    assert await save(confirmed=True) == ["0201100300000000"]

    (button,) = [
        row.entity_id
        for row in er.async_entries_for_device(er.async_get(hass), device)
        if row.unique_id.endswith("program_memory_2")
    ]
    with raises_key("button_confirmation_required"):
        await hass.services.async_call("button", "press", {"entity_id": button}, blocking=True)
    mock_bleak_client.write_gatt_char.reset_mock()
    await hass.services.async_call(
        DOMAIN, "press_confirmed", {"entity_id": button, "confirmed": True}, blocking=True
    )
    (sent,) = mock_bleak_client.write_gatt_char.await_args_list
    assert sent.args[1].hex() == "0301120300000000"


async def test_the_storage_page_taps_run_until_stop():
    controller, coordinator = make("rmt_relax", 14)
    await controller.start_notify()
    (cover,) = controller.motor_control_specs
    # The card holds with one Up and one Stop, like the app's two taps.
    assert cover.hold is None and controller.execution.hold == "latched"
    assert not controller.supports_preset_flat and not controller.held_control_options

    async def taps():
        await cover.open_fn(controller)
        await cover.stop_fn(controller)
        await cover.close_fn(controller)

    assert [frame for _, frame in await timeline(coordinator, taps)] == [
        "0101100100000000",
        "0201010000000000",
        "0301110100000000",
    ]
    timed = await timeline(coordinator, lambda: cover.timed_move_fn(controller, True, 400))
    assert timed == [(0, "0401100100000000"), (400, "0501010000000000")]


# Light, massage and heat


async def test_a_white_light_level_time_and_save():
    controller, coordinator = make("rmt_relax", 61)
    await controller.start_notify()
    assert not controller.supports_light_toggle_control

    async def adjust():
        await controller.set_light_level(200)
        await controller.set_light_time(30)
        await controller.save_light()

    assert await timeline(coordinator, adjust) == [
        (0, "01010105c8ffffff"),
        (0, "010301111e000000"),
        (500, "02010f05c8ffffff"),
    ]
    for value in (9, 121, 30.5):
        with raises_key("relax_remote_control"):
            await controller.set_light_time(value)


async def test_the_lamp_button_and_the_color_light():
    controller, coordinator = make("rmt_relax", 2)
    await controller.start_notify()
    await controller.lights_toggle()
    assert frames(coordinator) == ["0101010500000000"]

    controller, coordinator = make("gerbrsi", 100)
    await controller.start_notify()
    await controller.lights_on()
    await controller.lights_on_rgb((255, 16, 32), 200)
    await controller.lights_off()
    # The palette never sends a channel at zero.
    await controller.set_light_color((255, 0, 0))
    assert frames(coordinator) == [
        "0201010580ffffff",
        "03010105c82010ff",
        "0401000500000000",
        "05010105c80101ff",
    ]
    assert coordinator.controller_state[UNDER_BED_LIGHTS_RGB] == (255, 1, 1)
    assert coordinator.controller_state[UNDER_BED_LIGHTS_ON] is True


async def test_a_failed_light_write_shows_nothing():
    controller, coordinator = make("gerbrsi", 100)
    await controller.start_notify()
    coordinator.client.write_gatt_char.side_effect = BleakError("failed")
    with pytest.raises(BleakError):
        await controller.lights_on_rgb((1, 2, 3), 4)
    assert coordinator.controller_state.get(UNDER_BED_LIGHTS_ON) is None
    assert controller.local.rgb == (255, 255, 255)


async def test_timed_massage_sends_its_strength_after_the_mode():
    controller, coordinator = make("gerbrsi", 100)
    await controller.start_notify()

    async def massage():
        await controller.massage_force("foot", 3)  # Kept until the zone starts.
        await controller.massage_mode("foot", 2)
        await controller.massage_force("foot", 1)
        await controller.set_massage_timer(30)
        await controller.massage_mode("all", 1)
        await controller.massage_off()

    assert await timeline(coordinator, massage) == [
        (0, "0201050258020000"),
        (200, "030112020a000000"),
        (200, "0401050258020000"),
        (400, "0501120205000000"),
        (400, "0601050208070000"),
        (600, "0701120205000000"),
        (600, "0801070258020000"),
        (700, "0901100205000000"),
        (700, "0a01000200000000"),
    ]
    assert {coordinator.controller_state[key] for key in bed.MASSAGE_MODE.values()} == {"off"}


async def test_a_new_strength_restarts_only_a_massage_that_still_runs():
    controller, coordinator = make("gerbrsi", 100)

    async def reconnect():
        # Every connection gets a new controller; the massage runs on.
        coordinator.controller = bed.RelaxRemoteController(coordinator, controller.profile)
        await coordinator.controller.start_notify()
        return coordinator.controller

    async def session():
        await (await reconnect()).massage_mode("head", 1)
        controller.on_disconnect()
        await (await reconnect()).massage_force("head", 2)
        await asyncio.sleep(600)
        await (await reconnect()).massage_force("head", 3)
        await (await reconnect()).massage_mode("head", 1)
        await (await reconnect()).massage_off()
        await (await reconnect()).massage_force("head", 1)

    assert [frame[4:] for _, frame in await timeline(coordinator, session)] == [
        "010258020000",
        "110205000000",
        "010258020000",
        "110208000000",
        "010258020000",
        "11020a000000",
        "000200000000",
    ]


async def test_untimed_massage_zones_stop_together():
    controller, coordinator = make("cheers_relax", 4)
    await controller.start_notify()
    assert not controller.supports_massage_timer
    await controller.massage_mode("head", 1)
    await controller.massage_mode("foot", 3)
    assert coordinator.controller_state[bed.MASSAGE_MODE["head"]] == "mode_1"
    await controller.massage_mode("head", 0)
    assert frames(coordinator) == ["0101010200000000", "0201060200000000", "0301000200000000"]
    assert coordinator.controller_state[bed.MASSAGE_MODE["foot"]] == "off"


@pytest.mark.parametrize(("number", "second"), [(1000, "02"), (1024, "03")])
async def test_sofa_heat_steps(number, second):
    controller, coordinator = make("gerbrsi", number)
    await controller.start_notify()
    for level in (1, 2, 0):
        await controller.set_heat(level)
    assert frames(coordinator) == [
        "0201017000000000",
        f"0301{second}7000000000",
        "0401007000000000",
    ]


# Clocks


def clock(**changes):
    return AlarmRequest(
        **{"enabled": True, "hour": 8, "weekdays": (0, 2), "reference_time": datetime(2026, 12, 21, 7)}
        | changes
    )


@pytest.fixture
def set_now(monkeypatch):
    """Set the wall clock, which then runs with the event loop's."""

    def set_now(now):
        loop = asyncio.get_running_loop()
        start = loop.time()
        monkeypatch.setattr(
            bed.dt_util, "now", lambda: now + timedelta(seconds=loop.time() - start)
        )

    return set_now


async def test_both_clocks_send_a_countdown_then_their_function(monkeypatch):
    controller, coordinator = make("gerbrsi", 7)
    await controller.start_notify()

    async def program():
        # The report's own examples: V087 to V094.
        monkeypatch.setattr(bed.dt_util, "now", lambda: datetime(2026, 12, 21, 7))
        await controller.configure_alarm(clock(wake_action="backrest", massage=True))
        await controller.configure_alarm(
            clock(hour=6, weekdays=tuple(range(7)), wake_action="backrest")
        )
        monkeypatch.setattr(bed.dt_util, "now", lambda: datetime(2026, 12, 26, 7))
        await controller.configure_alarm(clock(slot=2, weekdays=(6,)))
        await controller.configure_alarm(clock(enabled=False))
        await controller.configure_alarm(clock(enabled=False, slot=2))

    sent = await timeline(coordinator, program)
    frozen = [row[2][2:] for row in REPORTS["gerbrsi"]["vectors"] if "V087" <= row[0] <= "V094"]
    assert [frame[2:] for _, frame in sent] == frozen
    assert [at for at, _ in sent] == [0, 150, 150, 300, 300, 450, 450, 450]


async def test_a_delayed_clock_counts_from_the_moment_it_is_sent(set_now):
    controller, coordinator = make("rmt_relax", 61)
    await controller.start_notify()
    with virtual_clock():
        # Monday night, with ten seconds left of the day when the action was called.
        called = datetime(2026, 12, 21, 23, 59, 50)
        set_now(called)
        request = clock(hour=0, minute=1, weekdays=(1,), reference_time=called)
        async with controller._ble_lock:
            task = asyncio.create_task(controller.configure_alarm(request))
            await asyncio.sleep(30)
        await task
    countdown, function = frames(coordinator)
    # 00:00:20 on Tuesday: 40 seconds left, and Tuesday is now the first day.
    assert (countdown[4:], function[4:]) == ("100428000000", "110400010000")


@pytest.mark.parametrize(
    ("changes", "error"),
    [
        ({"weekdays": ()}, "relax_remote_clock_repeat"),
        ({"slot": 2, "massage": True}, "relax_remote_sleep_clock"),
        ({"slot": 2, "wake_action": "backrest"}, "relax_remote_sleep_clock"),
    ],
)
def test_a_clock_the_app_cannot_set_is_refused(changes, error):
    controller, _ = make("gerbrsi", 7)
    with raises_key(error):
        controller.validate_alarm(clock(**changes))


# Storage bed password


@pytest.mark.parametrize(
    ("password", "value"),
    [("123456", 123456), ("012345", 148135), ("", 0), ("000000", 135790)],
)
def test_password_values(password, value):
    assert codec.password_value(password) == value


@pytest.mark.parametrize("password", ["12345", "1234567", "12345a", "１２３４５６"])
def test_password_must_have_six_digits(password):
    with pytest.raises(ValueError):
        codec.password_value(password)


@pytest.mark.parametrize(
    ("reply", "accepted"),
    [
        ("018103f000000000", True),
        ("018104f000000000", False),
        ("018203f000000000", None),
        ("0181", None),
    ],
)
def test_password_replies(reply, accepted):
    assert codec.password_reply(bytes.fromhex(reply)) is accepted


async def loaded_bed(hass, client, bed_type, number, reply=None):
    """A set up bed whose receiver answers a password with ``reply``."""
    from scripts.wire_inputs import case
    from scripts.wire_snapshot import FakeServices

    callbacks = []
    client.services = FakeServices(case("rmt_relax:16")[1])
    client.start_notify = AsyncMock(side_effect=lambda char, cb: callbacks.append((char, cb)))
    client.stop_notify = AsyncMock()

    async def write(_char, data, **_kwargs):
        if data[1] == 3 and reply:
            char, callback = callbacks[-1]
            callback(char, bytearray.fromhex(reply))

    client.write_gatt_char = AsyncMock(side_effect=write)
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Bed",
        unique_id=ADDRESS,
        data={
            "address": ADDRESS,
            "name": "Bed",
            CONF_BED_TYPE: bed_type,
            CONF_PROTOCOL_VARIANT: number,
            CONF_MOTOR_COUNT: app.MODELS[bed_type][int(number)].motor_count,
            CONF_HAS_MASSAGE: False,
            "disable_angle_sensing": True,
            "preferred_adapter": "auto",
            "connection_mode": "idle",
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    rows = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    return entry, next(row.device_id for row in rows if row.device_id)


@pytest.mark.parametrize("bed_type", list(app.MODELS))
async def test_a_dropped_connection_during_a_card_hold_reports_the_lost_stop(
    hass, mock_coordinator_connected, enable_custom_integrations, mock_bleak_client, bed_type
):
    from custom_components.adjustable_bed.runtime_data import entry_runtime

    entry, device = await loaded_bed(hass, mock_bleak_client, bed_type, "2")
    hold = hass.async_create_task(
        hass.services.async_call(
            DOMAIN,
            "timed_move",
            {
                "device_id": device,
                "motor": "feet",
                "direction": "up",
                "duration_ms": 750,
                "hold_owner": "card",
                "hold_generation": 1,
            },
            blocking=True,
        )
    )
    async with asyncio.timeout(2):
        while not mock_bleak_client.write_gatt_char.await_count:
            await asyncio.sleep(0.01)
    mock_bleak_client.is_connected = False
    entry_runtime(hass, entry.entry_id)._on_disconnect(mock_bleak_client)
    with pytest.raises(BedNotConnectedError):
        await hold
    sent = {c.args[1][2:4].hex() for c in mock_bleak_client.write_gatt_char.await_args_list}
    assert sent == {"0501"}


@pytest.mark.parametrize(
    ("data", "reply", "frame", "error"),
    [
        ({"password": "123456"}, "018103f000000000", "0300f040e20100", None),
        ({"password": "123456"}, "018104f000000000", "0300f040e20100", "relax_remote_password_refused"),
        ({"password": "123456"}, None, "0300f040e20100", "relax_remote_password_no_answer"),
        (
            {"password": "654321", "change": True, "password_confirmation": "654321"},
            "018103f000000000",
            "0302f0f1fb0900",
            None,
        ),
        (
            {"password": "654321", "change": True, "password_confirmation": "654321"},
            "018104f000000000",
            "0302f0f1fb0900",
            "relax_remote_password_timeout",
        ),
        ({"password": "654321", "change": True}, None, None, "relax_remote_password_confirmation"),
    ],
)
async def test_the_password_action(
    hass,
    mock_coordinator_connected,
    enable_custom_integrations,
    mock_bleak_client,
    monkeypatch,
    data,
    reply,
    frame,
    error,
):
    from custom_components.adjustable_bed.beds import base
    from custom_components.adjustable_bed.runtime_data import entry_runtime

    monkeypatch.setattr(base, "LIGHT_REPORT_WAIT_SECONDS", 0.1)
    entry, device = await loaded_bed(hass, mock_bleak_client, "rmt_relax", "16", reply)
    rows = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    (cover,) = [row for row in rows if row.domain == "cover"]
    assert cover.unique_id.endswith("storage_platform")
    call = hass.services.async_call(
        DOMAIN, "rmt_relax_password", {"device_id": device, **data}, blocking=True
    )
    if error:
        with raises_key(error):
            await call
    else:
        await call
    sent = [c.args[1].hex() for c in mock_bleak_client.write_gatt_char.await_args_list]
    assert [f[2:] for f in sent] == ([frame] if frame else [])
    trace = json.dumps(entry_runtime(hass, entry.entry_id).command_trace, default=str)
    assert frame is None or frame not in trace
    if frame:
        assert "redacted" in trace


async def test_a_stop_while_the_password_action_loads_cancels_it(
    hass, mock_coordinator_connected, enable_custom_integrations, mock_bleak_client, monkeypatch
):
    from custom_components.adjustable_bed.beds.relax_remote import services
    from custom_components.adjustable_bed.runtime_data import entry_runtime

    entry, device = await loaded_bed(hass, mock_bleak_client, "rmt_relax", "16", "018103f000000000")
    original = services.async_import_modules

    async def stopped(*args):
        await entry_runtime(hass, entry.entry_id).async_stop_command()
        await original(*args)

    monkeypatch.setattr(services, "async_import_modules", stopped)
    await hass.services.async_call(
        DOMAIN, "rmt_relax_password", {"device_id": device, "password": "123456"}, blocking=True
    )
    sent = [c.args[1].hex() for c in mock_bleak_client.write_gatt_char.await_args_list]
    assert sent == ["0101010000000000"]  # Only the STOP.


async def test_only_the_password_model_takes_a_password():
    controller, _ = make("rmt_relax", 14)
    with raises_key("relax_remote_control"):
        await controller.send_password("123456", change=False)


async def test_no_password_is_sent_without_a_way_to_hear_the_answer():
    controller, coordinator = make("rmt_relax", 16)
    service = coordinator.client.services[0]
    service.get_characteristic(carrier.NOTIFY).properties = ["read"]
    await controller.start_notify()
    with raises_key("relax_remote_gatt"):
        await controller.send_password("123456", change=True)
    assert not frames(coordinator)


# Link


@pytest.mark.parametrize(
    ("properties", "response"),
    [(("write",), True), (("write", "write-without-response"), False)],
)
async def test_the_write_type_follows_the_characteristic(properties, response):
    controller, coordinator = make("cheers_relax", 2, properties=properties)
    await controller.start_notify()
    await controller.preset_flat()
    assert coordinator.client.write_gatt_char.call_args.kwargs["response"] is response


def test_a_receiver_without_the_apps_service_is_refused():
    client = MagicMock(is_connected=True, services=[SimpleNamespace(uuid="0000ffe0")])
    with raises_key("relax_remote_gatt"):
        bed.select_link(client, app.GERBRSI)


async def test_gerbrsi_counts_like_easyctrl():
    controller, _ = make("gerbrsi", 1)
    assert isinstance(controller.local.counters, easyctrl.Counters)
