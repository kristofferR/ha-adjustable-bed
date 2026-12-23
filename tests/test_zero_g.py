"""ZERO G 1.1 frozen Nordic ASCII vectors and app profile behavior."""

from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.exceptions import ServiceValidationError

from custom_components.adjustable_bed.beds.richmat_legacy.protocol import LocalState, begin, packet
from custom_components.adjustable_bed.button import ControllerActionButton
from custom_components.adjustable_bed.card import CARD_PRESETS
from custom_components.adjustable_bed.profiles.richmat_legacy import (
    choices,
    matching_profile,
    profiles,
)
from tests.richmat_legacy_vectors import ZERO_G
from tests.test_casper_base import frames
from tests.test_richmat_legacy import clock as clock
from tests.test_richmat_legacy import make


def test_zero_g_all_frozen_literals_match_existing_nordic_codec():
    vectors = ZERO_G["vectors"]
    assert len(vectors) == 646
    for vector in vectors:
        expected = [bytes.fromhex(frame) for frame in vector["expected_attempts"]]
        assert [packet(frame.decode("ascii")) for frame in expected] == expected, vector["id"]


@pytest.mark.parametrize("prefix", ZERO_G["prefixes"])
def test_zero_g_prefix_and_exact_variant(prefix):
    assert matching_profile("zero_g", prefix + "Suffix") == prefix
    assert set(choices("zero_g")) == set(ZERO_G["prefixes"])


def test_zero_g_rejects_other_apps_and_wrong_case():
    for name in ("v1", "Vi123", "RE", "MX", "Bed"):
        assert matching_profile("zero_g", name) == ""


_UNEXPOSED = {
    "01:h26_mhdec", "02:h26_mhdec", "0B:h26_mhdec", "GV:btn_poweroff",
    "M2:h26_mhdec", "M3:h26_mhdec", "ON:tv_post2", "ON:tv_set",
    "T2:h26_mhdec", "T3:h26_mhdec",
    "T4:h26_mhdec", "TH:tv_set", "TL:iv_post7", "TW:iv_post7", "TZ:iv_post7",
}


def test_every_exposed_layout_reproduces_the_frozen_gesture_phases():
    for vector in ZERO_G["vectors"]:
        inputs = vector["inputs"]
        command = inputs["command"]
        if command in _UNEXPOSED:
            continue

        screen, key = command.split(":", 1)
        code = screen.removesuffix("/massage")
        profile = profiles()[f"zero_g:{code}"]
        if key == "entry":
            writes = profile.startup
        elif key.startswith("left_img/stage"):
            stage = profile.routine[int(key[-1]) - 1]
            counter = inputs["counter"]
            marker = stage.marker_limit is None or 1 <= counter <= stage.marker_limit
            refresh = marker or inputs.get("prior_stage_selected")
            writes = (
                (stage.marker,) * bool(marker)
                + (stage.refresh,) * (inputs["ticks"] if refresh else 0)
                + (stage.release,)
            )
        else:
            key = ("massage_" if screen.endswith("/massage") else "") + key
            if key.endswith(("/tap", "/save")):
                key, event = key.split("/")
            else:
                key, event = key.replace("/", "_"), "gesture"
            action = profile.action(key)
            phase = begin(action, LocalState(0))
            if event == "save":
                assert action.delayed_save is not None
                delay, value = action.delayed_save
                writes = (
                    (value, *phase.cleanup)
                    if not inputs["up"] and inputs["elapsed_ms"] >= delay
                    else ()
                )
            else:
                writes = phase.down
                count = 0
                for _ in range(inputs.get("ticks", 0)):
                    tick, count = phase.tick(count)
                    writes += tick
                writes += phase.release(count)
        actual = [packet(value).hex().upper() for value in writes]
        expected = vector["expected_attempts"]
        if command == "TL:iv_post8":
            # The press sends an older remote's light code; its repeat timer has 3C.
            assert expected == ["32", "6E"]
            expected = ["3C", "6E"]
        assert actual == expected, vector["id"]


@pytest.mark.parametrize(
    ("code", "key", "expected"),
    [
        ("LP", "h26_tv", ["6d", "32", "6e"]),
        ("02", "h26_zg", ["6d", "45", "45", "45", "6e"]),
        ("GV", "btn_power_foot", ["6d", "33", "6e"]),
        ("M2", "h26_mhinc", ["3c", "6e"]),
        ("V1", "img_memory_one", ["58", "58", "58", "6e"]),
    ],
)
async def test_button_press_sends_one_control_event(clock, code, key, expected):
    controller, coordinator = make("zero_g", code)
    await controller.start_notify()
    await controller.action(key, press=True)
    assert frames(coordinator) == expected


@pytest.mark.parametrize("code", ["T2", "T3"])
@pytest.mark.parametrize(
    ("key", "name", "tick"),
    [
        ("h26_mhinc", "Toggle Light", "3c"),
        ("h26_moff", "Massage: Timer / Off", "5f"),
        ("h26_mfinc", "Massage: Head Up", "4c"),
        ("h26_mode", "Massage mode", "48"),
        ("h26_mfdec", "Massage: Foot Up", "4e"),
    ],
)
async def test_touch_keys_are_named_after_the_picture_shown_once_touched(clock, code, key, name, tick):
    controller, coordinator = make("zero_g", code)
    await controller.start_notify()
    spec = next(s for s in controller.controller_button_specs if s.key == f"richmat_legacy_{key}")
    assert spec.name == name and spec.hold is None
    await spec.press_fn(controller)
    assert frames(coordinator) == ["6d", tick, "6e"]


@pytest.mark.parametrize("code", ["T2", "T3", "T4", "ON", "TH", "01"])
async def test_covers_move_the_section_they_name(clock, code):
    controller, coordinator = make("zero_g", code)
    await controller.start_notify()
    covers = {spec.key: spec.hold for spec in controller.motor_control_specs}
    for control, command in (
        (covers["back"].up_control, "24"), (covers["back"].down_control, "25"),
        (covers["legs"].up_control, "26"), (covers["legs"].down_control, "27"),
    ):
        coordinator.client.write_gatt_char.reset_mock()
        await controller.hold_control(control, 1000)
        assert set(frames(coordinator)) == {"6d", command, "6e"}


async def test_on_flat_and_p_recall_positions(clock):
    controller, coordinator = make("zero_g", "ON")
    await controller.start_notify()
    specs = {spec.key: spec for spec in controller.controller_button_specs}
    for key, name, code in (("up_btn", "Flat", "31"), ("down_btn", "Position P", "2e")):
        spec = specs[f"richmat_legacy_{key}"]
        assert spec.name == name and spec.invalidates_position
        coordinator.client.write_gatt_char.reset_mock()
        await controller.hold_control(spec.hold.control, 400)
        assert set(frames(coordinator)) == {"6d", code, "6e"}


@pytest.mark.parametrize(
    ("code", "name"),
    [("T2", "preset_memory_3"), ("T3", "preset_memory_3"), ("02", "preset_zero_g"),
     ("0B", "preset_zero_g"), ("T4", "preset_zero_g")],
)
async def test_counter_preset_keeps_its_key_and_shows_the_layouts_label(clock, code, name):
    # T2 and T3 draw SET on this key: like their M1 and M2, a tap recalls it and
    # a long hold stores it, so it is a third memory there and zero gravity elsewhere.
    controller, coordinator = make("zero_g", code)
    await controller.start_notify()
    specs = {spec.key: spec for spec in controller.controller_button_specs}
    recall, save = specs["richmat_legacy_h26_zg"], specs["richmat_legacy_h26_zg_save"]
    assert recall.translation_key == name
    assert (save.translation_key == "program_memory_3") == (name == "preset_memory_3")
    assert recall.invalidates_position and save.requires_confirmation
    await recall.press_fn(controller)
    assert frames(coordinator) == ["6d", "45", "45", "45", "6e"]


async def test_v1_startup_save_delay_and_confirmation(clock):
    controller, coordinator = make("zero_g", "V1")
    await controller.async_on_connect(MagicMock())
    assert frames(coordinator) == ["6d"]
    specs = {spec.key: spec for spec in controller.controller_button_specs}
    save = specs["richmat_legacy_img_memory_one_save"]
    assert save.requires_confirmation and save.enforce_confirmation and save.hold is None
    memory = specs["richmat_legacy_h26_mema"]
    assert memory.card == CARD_PRESETS and memory.invalidates_position
    assert not save.invalidates_position
    assert save.confirmed_press_fn is not None
    await save.confirmed_press_fn(controller)
    assert clock[0] == 4.0
    assert frames(coordinator) == ["6d", "64", "6e"]


@pytest.mark.parametrize(
    ("layout", "key", "expected"),
    [
        ("01", "h26_remmema", ["6d", "2b", "6e"]),
        ("02", "h26_zg_save", ["6d", "66", "6e"]),
        ("V1", "img_memory_one_save", ["64", "6e"]),
    ],
)
async def test_zero_g_save_button_only_runs_through_confirmed_press(clock, hass, layout, key, expected):
    controller, coordinator = make("zero_g", layout)
    await controller.start_notify()
    spec = next(
        s for s in controller.controller_button_specs if s.key == f"richmat_legacy_{key}"
    )
    runtime = MagicMock(capability_controller=controller)
    button = ControllerActionButton(runtime, spec)
    button.hass = hass

    async def execute(press, **_kwargs):
        await press(controller)

    runtime.async_execute_controller_command = AsyncMock(side_effect=execute)
    with pytest.raises(ServiceValidationError) as regular:
        await button.async_press()
    with pytest.raises(ServiceValidationError) as declined:
        await button.async_press_confirmed(False)
    assert regular.value.translation_key == declined.value.translation_key == "button_confirmation_required"
    runtime.async_execute_controller_command.assert_not_awaited()
    with pytest.raises(ServiceValidationError) as bypass:
        await spec.press_fn(controller)
    assert bypass.value.translation_key == "confirmation_required"
    assert frames(coordinator) == []

    await button.async_press_confirmed(True)
    assert frames(coordinator) == expected


async def test_zero_g_does_not_offer_low_level_memory_or_raw_save_commands(clock):
    controller, coordinator = make("zero_g", "02")
    await controller.start_notify()
    with pytest.raises(NotImplementedError, match="dedicated Save control"):
        await controller.program_memory(1)
    with pytest.raises(NotImplementedError, match="dedicated Save control"):
        await controller.program_memory_confirmed(1)
    with pytest.raises(NotImplementedError, match="declared app control"):
        await controller.write_command(bytes.fromhex("66"))
    assert frames(coordinator) == []


@pytest.mark.parametrize("cancel_during_flat", (False, True))
async def test_v1_only_runs_confirmed_bounded_stages(clock, cancel_during_flat, hass):
    controller, coordinator = make("zero_g", "V1")
    await controller.start_notify()
    sequence = next(
        s for s in controller.controller_button_specs
        if s.key == "richmat_legacy_position_sequence"
    )
    assert sequence.requires_confirmation and sequence.enforce_confirmation and sequence.hold is None
    runtime = MagicMock(capability_controller=None)
    button = ControllerActionButton(runtime, sequence)
    button.hass = hass

    async def execute(press, **_kwargs):
        await press(controller)

    runtime.async_execute_controller_command.side_effect = execute
    if cancel_during_flat:
        async def stop(_char, payload, *, response):
            if payload == b"1":
                coordinator.cancel_command.set()

        coordinator.client.write_gatt_char.side_effect = stop

    with pytest.raises(ServiceValidationError):
        await button.async_press()
    assert not frames(coordinator)
    await button.async_press_confirmed(True)
    groups = "".join(chr(int(byte, 16)) for byte in frames(coordinator)).split("n")
    assert groups[-1] == ""
    if cancel_during_flat:
        assert groups == ["m1", ""]
    else:
        assert clock[0] == 28
        assert [set(group) for group in groups[:-1]] == [{"m", "1"}, {"m", "$"}, {"m", "&"}]
        assert groups[0].count("m") == 3


@pytest.mark.parametrize(
    ("properties", "response"),
    [
        (["write"], True),
        (["write-without-response"], False),
        (["write", "write-without-response"], False),
    ],
)
async def test_zero_g_uses_android_characteristic_write_default(clock, properties, response):
    controller, coordinator = make("zero_g", "V1")
    writer = coordinator.client.services[0].characteristics[0]
    writer.properties = properties
    await controller.start_notify()
    await controller.action("h26_flattest1", press=True)
    assert frames(coordinator) == ["31", "6e"]
    assert [call.kwargs["response"] for call in coordinator.client.write_gatt_char.call_args_list] == [
        response, response,
    ]


def test_zero_g_prefix_suggests_an_app_only_on_shared_nordic_service(mock_bluetooth_service_info):
    from custom_components.adjustable_bed.const import NORDIC_UART_SERVICE_UUID
    from custom_components.adjustable_bed.detection import detect_bed_type_detailed

    info = mock_bluetooth_service_info
    info.name = "V1test"
    info.service_uuids = [NORDIC_UART_SERVICE_UUID]
    result = detect_bed_type_detailed(info)
    assert result.bed_type != "zero_g"
    assert "zero_g" in (result.ambiguous_types or [])
    info.name = "v1test"
    result = detect_bed_type_detailed(info)
    assert "zero_g" not in (result.ambiguous_types or [])


async def test_lp_stop_sends_the_complete_stop_gesture_even_after_movement_cancels(clock):
    controller, coordinator = make("zero_g", "LP")
    await controller.start_notify()
    coordinator.cancel_command.set()
    await controller.stop_all()
    assert frames(coordinator) == ["6d", "32", "6e"]


async def test_zero_g_stop_interrupts_remaining_short_recall_frames(clock):
    controller, coordinator = make("zero_g", "02")
    await controller.start_notify()

    async def stop(_characteristic, payload, *, response):
        if payload == b"E":
            coordinator.cancel_command.set()

    coordinator.client.write_gatt_char.side_effect = stop
    await controller.action("h26_zg", press=True)
    assert frames(coordinator) == ["6d", "45", "6e"]
