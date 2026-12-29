"""CheersSleep 2.9 controls through the factory and Home Assistant entities."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from bleak.exc import BleakError
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed.beds.cheerssleep import controller as bed
from custom_components.adjustable_bed.beds.cheerssleep import state_keys as keys
from custom_components.adjustable_bed.binary_sensor import AdjustableBedControllerStateBinarySensor
from custom_components.adjustable_bed.button import ControllerActionButton, _button_entities_for
from custom_components.adjustable_bed.codec import cheerssleep as codec
from custom_components.adjustable_bed.const import CONF_PRODUCT_TYPE, DOMAIN, SIDE_BOTH
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.cover import _cover_entities_for
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.light import _light_entities_for
from custom_components.adjustable_bed.number import AdjustableBedControllerNumber
from custom_components.adjustable_bed.runtime_data import loaded_runtime
from custom_components.adjustable_bed.sensor import AdjustableBedControllerStateSensor
from custom_components.adjustable_bed.setup_questions import _cheerssleep_settings, setup_profile
from tests.cheerssleep_vectors import VECTORS_290
from tests.error_helpers import raises_key
from tests.hold_lease_wire import virtual_clock
from tests.test_cheerssleep import clock as _cheerssleep_clock
from tests.test_cheerssleep import entity_runtime, frames, make, speaker

clock = _cheerssleep_clock

FRAME = {row["id"]: row["expected_bytes"] for row in VECTORS_290}
MOVEMENT = (
    (288, None, 1, ("storage_lift",)),
    (289, None, 3, ("left_back", "right_back", "storage_lift")),
    (290, None, 9, ("left_back", "right_back", "legs", "all")),
    (291, None, 17, ("left_back", "right_back", "legs", "all")),
    (292, None, 25, ("neck", "back", "lumbar", "legs")),
    (293, None, 33, ("neck", "back", "lumbar", "legs")),
    (295, None, 41, ("back", "lumbar", "legs", "all")),
    (296, None, 49, ("back", "legs", "all")),
    (297, None, 55, ("back", "legs", "all")),
    (294, "right", 61, ("back", "legs", "all")),
    (294, "left", 61, ("back", "legs", "all")),
)
MODELS = tuple(range(288, 298))


def adv(key):
    return SimpleNamespace(
        name="",
        address="AA:BB:CC:DD:EE:98",
        service_uuids=[],
        service_data={},
        manufacturer_data={1: b"", 89: bytes((0, 0, key - 89))},
    )


async def setup(key, *, side=None, manufacturer=None):
    _, c = make(key)
    data = c.entry.data
    # Include the same seeded selector in the factory inputs as Bluetooth setup.
    del data[CONF_PRODUCT_TYPE]
    info = adv(key) if key >= 288 else None
    if info is not None:
        profile = setup_profile("cheerssleep")
        assert profile is not None and profile.seed is not None
        data.update(profile.seed(c.hass, data, info))
        assert data[CONF_PRODUCT_TYPE] == str(key)
    else:
        data[CONF_PRODUCT_TYPE] = str(key)
    ctrl = await create_controller(
        c,
        "cheerssleep",
        "auto",
        c.client,
        manufacturer_data=manufacturer or (info.manufacturer_data if info else {}),
    )
    assert isinstance(ctrl, bed.CheersSleepController)
    c.controller = ctrl
    await ctrl.start_notify()
    runtime = entity_runtime(ctrl, c)
    runtime.controller_side = runtime.entity_side = side

    async def execute(command, **_kwargs):
        with ctrl.side_scope(side):
            await command(ctrl)

    runtime.async_execute_controller_command.side_effect = execute
    return ctrl, c, runtime


def buttons(ctrl, runtime):
    return {
        spec.key: ControllerActionButton(runtime, spec) for spec in ctrl.controller_button_specs
    }


def report(c, frame):
    c.client.start_notify.call_args.args[1](None, bytearray.fromhex(frame))


@pytest.mark.parametrize("key,side,first,axes", MOVEMENT)
async def test_model_motion_controls_send_only_their_routes(hass, clock, key, side, first, axes):
    ctrl, c, runtime = await setup(key, side=side)
    motion = {
        entity.entity_description.key: entity for entity in _cover_entities_for(hass, runtime)
    }
    assert tuple(motion) == axes
    for index, axis in enumerate(axes):
        cover = motion[axis]
        cover.async_write_ha_state = MagicMock()
        for offset, action in enumerate((cover.async_open_cover, cover.async_close_cover)):
            c.client.write_gatt_char.reset_mock()
            await action()
            vector = f"N{first + index * 2 + offset:03}" + ("-2" if side == "left" else "")
            assert frames(c) == [FRAME[vector]] * c.motor_pulse_count + [FRAME["N067"]]
    c.client.write_gatt_char.reset_mock()
    await ctrl.stop_all()
    assert frames(c) == [FRAME["N067"]]


@pytest.mark.parametrize("key", MODELS)
async def test_setup_refresh_flat_and_memory(hass, clock, key):
    ctrl, c, runtime = await setup(key)
    assert detect_bed_type_detailed(adv(key)).bed_type == "cheerssleep"
    await ctrl.async_on_connect(None)
    startup = [
        FRAME["N079"] if key in (288, 293) else FRAME["N078"],
        *([FRAME["N080"]] if key == 289 else []),
    ]
    assert frames(c) == startup
    entities = _button_entities_for(hass, runtime)
    index = {entity.unique_id.removeprefix("cheerssleep_"): entity for entity in entities}
    c.client.write_gatt_char.reset_mock()
    if key != 288:
        await index["preset_flat"].async_press()
        assert frames(c) == [FRAME["N069-2" if key == 294 else "N068"]]
    else:
        assert "preset_flat" not in index
    expected = 1 if key == 289 else 0 if key in (288, 290, 297) else 2
    for slot in (1, 2):
        save = index.get(f"program_memory_{slot}")
        recall = index.get(f"preset_memory_{slot}")
        if slot > expected:
            assert save is None and recall is None
            continue
        c.client.write_gatt_char.reset_mock()
        assert isinstance(save, ControllerActionButton) and recall is not None
        with raises_key("button_confirmation_required", ServiceValidationError):
            await save.async_press()
        with raises_key("button_confirmation_required", ServiceValidationError):
            await save.async_press_confirmed(False)
        assert not frames(c)
        await save.async_press_confirmed(True)
        await recall.async_press()
        if key == 294:
            assert frames(c) == [
                FRAME["N073-2" if slot == 1 else "N077-2"],
                FRAME["N071-2" if slot == 1 else "N075-2"],
            ]
        else:
            assert frames(c) == [
                FRAME["N072" if slot == 1 else "N076"],
                FRAME["N070" if slot == 1 else "N074"],
            ]
    c.client.write_gatt_char.reset_mock()
    await buttons(ctrl, runtime)["cheerssleep_refresh"].async_press()
    assert frames(c) == startup


@pytest.mark.parametrize(
    "key,side", [(291, None), (292, None), (294, "left"), (294, "right"), (295, None), (296, None)]
)
async def test_massage_keys_and_unsigned_feedback(clock, key, side):
    ctrl, c, runtime = await setup(key, side=side)
    controls = buttons(ctrl, runtime)
    for action, vector in zip(("head", "foot", "mode"), (84, 86, 88), strict=True):
        c.client.write_gatt_char.reset_mock()
        await controls[f"cheerssleep_massage_{action}"].async_press()
        variant = f"N{vector + (key == 294):03}" + ("-2" if side == "left" else "")
        assert frames(c) == [FRAME[variant]]
    c.client.write_gatt_char.reset_mock()
    await controls["toggle_light"].async_press()
    assert frames(c) == [FRAME["N082"]]
    sensors = [
        AdjustableBedControllerStateSensor(runtime, spec)
        for spec in ctrl.controller_state_sensor_specs
    ]
    report(c, "eeb000bb000002ff0301")
    assert [sensor.native_value for sensor in sensors] == [0, 3, 1]
    report(c, "eeb000aa000004010201")
    assert [sensor.native_value for sensor in sensors] == [0, 3, 1]


@pytest.mark.parametrize("key", [288, 289, 293])
async def test_rgb_light_feedback_and_native_color_and_brightness(hass, clock, key):
    ctrl, c, runtime = await setup(key)
    light, *extra_lights = _light_entities_for(hass, runtime)
    light.hass = hass
    light.async_write_ha_state = MagicMock()
    light.async_get_last_state = AsyncMock(return_value=None)
    report(c, "eed00000112233ff0100643c0000000001")
    await light.async_added_to_hass()
    try:
        assert light.is_on and light.rgb_color == (17, 34, 51) and light.brightness == 255
        if key == 289:
            report(c, "eed0000000000000000000000000000000")
            assert light.is_on
        await light.async_turn_on(rgb_color=(17, 34, 51), brightness=255)
        if key == 293:
            color, level, release = (FRAME[x] for x in ("N109", "N110-2", "N113"))
            assert frames(c) == [color] * 3 + [release] * 3 + [level] * 3 + [release] * 3
        else:
            assert frames(c) == [FRAME["N107"], FRAME["N108-2"]]
        c.client.write_gatt_char.reset_mock()
        if key == 289:
            (foot,) = extra_lights
            foot.hass = hass
            foot.async_write_ha_state = MagicMock()
            await foot.async_added_to_hass()
            try:
                report(c, "eeb00000000000000001")
                assert foot.is_on
                await foot.async_turn_on()
                assert not frames(c)
                await foot.async_turn_off()
                assert frames(c) == [FRAME["N083"], FRAME["N078"]]
                report(c, "eeb00000000000000000")
                assert not foot.is_on
                c.client.write_gatt_char.reset_mock()
                await foot.async_toggle()
                assert frames(c) == [FRAME["N083"], FRAME["N078"]]
            finally:
                await foot.async_will_remove_from_hass()
        if key == 293:
            for suffix in ("ambient", "strip"):
                await buttons(ctrl, runtime)[f"cheerssleep_{suffix}_light_toggle"].async_press()
            assert frames(c) == [FRAME["N082"], FRAME["N083"]]
    finally:
        await light.async_will_remove_from_hass()


@pytest.mark.parametrize("key", [288, 289, 293])
async def test_brightness_zero_reaches_the_bed_without_toggling_power(hass, clock, key):
    from custom_components.adjustable_bed.beds.cheerssleep.services import register_services
    from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator

    ctrl, c, _ = await setup(key)
    report(c, "eed00000112233320132643c0032000001")
    target = MagicMock(spec=AdjustableBedCoordinator)
    target.name = "CheersSleep"
    target.controller_side = None
    target.bed_type = "cheerssleep"
    target.capability_controller = ctrl

    async def execute(command, **_kwargs):
        await command(ctrl)

    target.async_execute_controller_command = AsyncMock(side_effect=execute)
    register_services(hass)
    with patch(
        "custom_components.adjustable_bed.services._resolve_sided_targets",
        return_value=([(target, SIDE_BOTH)], []),
    ):
        await hass.services.async_call(
            DOMAIN,
            "cheerssleep",
            {"device_id": ["bed"], "operation": "light_brightness", "value": 0},
            blocking=True,
        )
    expected = [FRAME["N110"]] * 3 + [FRAME["N113"]] * 3 if key == 293 else [FRAME["N108"]]
    assert frames(c) == expected


@pytest.mark.parametrize("key", [153, 154, 169])
async def test_as_speaker_toggles_short_feedback_and_local_flip(clock, key):
    ctrl, c, _ = await setup(key)
    player = speaker(ctrl, c)
    for incoming, first, second in (
        ("eed00000000000000001", "C0436-D0-playing-1", "C0436-D0-playing-0"),
        ("eed00000000000000000", "C0436-D0-playing-0", "C0436-D0-playing-1"),
    ):
        report(c, incoming)
        report(c, "eed000000000000000")
        for vector in (first, second):
            c.client.write_gatt_char.reset_mock()
            await player.async_media_play_pause()
            assert frames(c) == [FRAME[vector]] * 3 + [FRAME["N113"]] * 3 + [FRAME["N081"]]


async def test_400i_audio_controls_and_feedback(clock):
    ctrl, c, runtime = await setup(293)
    report(c, "eed000001122333201327f803532000001")
    player = speaker(ctrl, c)
    volumes = {
        str(spec.state_key): AdjustableBedControllerNumber(runtime, spec)
        for spec in ctrl.controller_number_specs
    }
    assert player.volume_level == 0.5
    assert volumes[str(keys.BASS)].native_value == 100
    assert volumes[str(keys.SONIC_LEVEL)].native_value == 0
    for action, vector in (
        (player.async_media_previous_track, "N100"),
        (buttons(ctrl, runtime)["cheerssleep_play_pause"].async_press, "N101"),
        (player.async_media_next_track, "N102"),
    ):
        clock[0] += 0.5
        c.client.write_gatt_char.reset_mock()
        await action()
        assert frames(c) == [FRAME[vector], FRAME["N103"]]
        await action()
        assert frames(c) == [FRAME[vector], FRAME["N103"]]
    for action, vector, suffix in (
        (lambda: player.async_set_volume_level(1), "N104-2", [FRAME["N081"]]),
        (lambda: volumes[str(keys.BASS)].async_set_native_value(100), "N105-2", []),
        (lambda: volumes[str(keys.SONIC_LEVEL)].async_set_native_value(100), "N106-2", []),
    ):
        c.client.write_gatt_char.reset_mock()
        await action()
        assert frames(c) == [FRAME[vector]] * 3 + [FRAME["N113"]] * 3 + suffix
    clock[0] += 2
    report(c, "eed000001122333210327f800132000001")
    with raises_key("cheerssleep_music_mode_required", ServiceValidationError):
        await player.async_media_next_track()
    indicators = {
        spec.state_key: AdjustableBedControllerStateBinarySensor(runtime, spec)
        for spec in ctrl.controller_state_binary_sensor_specs
    }
    assert indicators[keys.BLUETOOTH_AUDIO].is_on
    assert not indicators[keys.MUSIC_MODE].is_on


async def test_400i_readback_during_slider_edit(clock):
    ctrl, c, _ = await setup(293)
    report(c, "eed00000112233320132141e3532000001")
    player = speaker(ctrl, c)
    await ctrl.set_level("bass", 100)

    async def reply(_characteristic, frame, **_kwargs):
        if frame.hex() == FRAME["N081"]:
            report(c, "eed0000011223332004b15283532000001")

    c.client.write_gatt_char.side_effect = reply
    await player.async_set_volume_level(0.75)
    assert player.volume_level == 0.75
    assert c.controller_state[keys.SONIC_LEVEL] == 40
    assert c.controller_state[keys.BASS] == 100
    assert c.controller_state[keys.MUSIC_MODE] is False
    with raises_key("cheerssleep_music_mode_required", ServiceValidationError):
        await player.async_media_next_track()
    clock[0] += 2
    report(c, "eed0000011223332004b15283532000001")
    assert c.controller_state[keys.BASS] == 21


@pytest.mark.parametrize("control", ["bass", "sonic_back", "play_pause"])
async def test_400i_busy_writer_preserves_key_intervals(control, monkeypatch):
    ctrl, c, _ = await setup(293)
    report(c, "eed00000112233320132141e3532000001")
    submitted = []
    with virtual_clock() as timer:
        monkeypatch.setattr(bed, "monotonic", timer.time)

        async def write(_characteristic, frame, **_kwargs):
            submitted.append(round(timer.time() * 1000))
            if control == "bass" and len(submitted) == 2:
                await asyncio.sleep(0.18)

        c.client.write_gatt_char.side_effect = write
        async with ctrl.ble_lock:
            if control == "bass":
                action = ctrl.set_level("bass", 100)
            elif control == "sonic_back":
                action = ctrl.sonic_action(control)
            else:
                action = ctrl.music_action(control)
            task = asyncio.create_task(action)
            await asyncio.sleep(0.25)
        await task
        if control == "sonic_back":
            assert ctrl._sonic_release and ctrl._sonic_query
            await asyncio.gather(ctrl._sonic_release, ctrl._sonic_query)
    if control == "bass":
        assert submitted == [250, 350, 530, 630, 730, 830]
    elif control == "sonic_back":
        assert submitted == [250, 370, 450]
    else:
        assert submitted == [250, 370]


async def test_400i_home_gestures_and_shared_sonic_callback():
    with virtual_clock():
        ctrl, c, runtime = await setup(293)
        controls = buttons(ctrl, runtime)
        for action, vector in (
            ("sonic_back", "N093"),
            ("sonic_foot", "N094"),
            ("sonic_toggle", "N095"),
            ("sonic_mode_1", "N096"),
            ("sonic_mode_2", "N097"),
        ):
            c.client.write_gatt_char.reset_mock()
            await controls[f"cheerssleep_{action}"].async_press()
            assert ctrl._sonic_release and ctrl._sonic_query
            await asyncio.gather(ctrl._sonic_release, ctrl._sonic_query)
            assert frames(c) == [FRAME[vector], FRAME["N099"], FRAME["N081"]]
        c.client.write_gatt_char.reset_mock()
        await controls["cheerssleep_sonic_back"].async_press()
        first = ctrl._sonic_release
        await asyncio.sleep(0.06)
        await controls["cheerssleep_sonic_foot"].async_press()
        assert first and first.cancelling()
        assert ctrl._sonic_release and ctrl._sonic_query
        await asyncio.gather(ctrl._sonic_release, ctrl._sonic_query)
        assert frames(c) == [FRAME["N093"], FRAME["N094"], FRAME["N099"], FRAME["N081"]]
        c.client.write_gatt_char.reset_mock()
        await ctrl.hold_control("sonic_switch", 10)
        assert ctrl._sonic_query
        await ctrl._sonic_query
        assert frames(c) == [FRAME["N081"]]
        c.client.write_gatt_char.reset_mock()
        await controls["cheerssleep_sonic_switch"].async_press()
        assert ctrl._sonic_release and ctrl._sonic_query
        await asyncio.gather(ctrl._sonic_release, ctrl._sonic_query)
        assert frames(c) == [FRAME["N098"], FRAME["N099"], FRAME["N081"]]


async def test_sonic_zero_does_not_end_a_new_motor_hold():
    with virtual_clock():
        ctrl, c, runtime = await setup(293)
        await buttons(ctrl, runtime)["cheerssleep_sonic_back"].async_press()
        await ctrl.hold_control("back_up", 250)
        assert ctrl._sonic_release and ctrl._sonic_query
        await asyncio.gather(ctrl._sonic_release, ctrl._sonic_query)
        motor = FRAME["N035"]
        assert frames(c) == [
            FRAME["N093"],
            motor,
            motor,
            FRAME["N099"],
            # The query and the third motor refresh can fall on the same GATT tick.
            *frames(c)[4:6],
            FRAME["N067"],
        ]
        assert set(frames(c)[4:6]) == {motor, FRAME["N081"]}


@pytest.mark.parametrize("extended", [True, False])
async def test_extended_gatt_fallback_is_independent_of_p3_byte_order(extended):
    _, c = make(294)
    tx = MagicMock(uuid="00003588-0000-1000-8000-00805f9b34fb", properties=["write"])
    rx = MagicMock(uuid="00003589-0000-1000-8000-00805f9b34fb", properties=["notify"])
    service = MagicMock(uuid="00003587-0000-1000-8000-00805f9b34fb", characteristics=[tx, rx])
    service.get_characteristic.return_value = None
    c.client.services = [service]
    ctrl = await create_controller(
        c,
        "cheerssleep",
        "auto",
        c.client,
        manufacturer_data=adv(294).manufacturer_data if extended else {294: b""},
    )
    c.controller = ctrl
    if not extended:
        with pytest.raises(ConnectionError, match="writable and notifying"):
            await ctrl.start_notify()
        return
    await ctrl.start_notify()
    assert c.client.start_notify.call_args.args[0] == rx
    await ctrl.preset_flat()
    assert c.client.write_gatt_char.call_args.args[0] == tx
    assert frames(c) == [FRAME["N069-2"]]
    assert rx.uuid != codec.NOTIFY


async def test_fallback_notification_redacts_legacy_health_payload(caplog):
    from custom_components.adjustable_bed.ble_diagnostics import BLEDiagnosticRunner

    ctrl, _c = make(45)
    uuid = "00003589-0000-1000-8000-00805f9b34fb"
    private = bytes.fromhex("01870f481200000205")
    with caplog.at_level("DEBUG"):
        ctrl.forward_raw_notification(uuid, private)
    assert private.hex() not in caplog.text
    assert f"{len(private)} bytes" in caplog.text
    assert BLEDiagnosticRunner._private_relax_remote_value(uuid, private)
    assert not BLEDiagnosticRunner._private_relax_remote_value(uuid, bytes.fromhex("eed00100c0"))


async def test_as200_native_ambience_toggle_with_empty_status(hass, clock, monkeypatch):
    from custom_components.adjustable_bed.beds import base

    monkeypatch.setattr(base, "LIGHT_REPORT_WAIT_SECONDS", 0)
    _ctrl, c, runtime = await setup(289)
    light, _foot = _light_entities_for(hass, runtime)
    light.hass = hass
    light.async_write_ha_state = MagicMock()
    light.async_get_last_state = AsyncMock(return_value=None)
    await light.async_added_to_hass()

    async def empty_status(_characteristic, frame, **_kwargs):
        if frame.hex() == FRAME["N080"]:
            report(c, "eed0000000000000000000000000000000")

    c.client.write_gatt_char.side_effect = empty_status
    try:
        with raises_key("light_state_unknown", ServiceValidationError):
            await light.async_turn_on()
        assert frames(c) == [FRAME["N080"]]
        c.client.write_gatt_char.reset_mock()

        await light.async_toggle()
        assert frames(c) == [FRAME["N111"], FRAME["N080"]]
        assert light.state is None

        c.client.write_gatt_char.reset_mock()
        toggle = next(
            button
            for button in _button_entities_for(hass, runtime)
            if button.unique_id == "cheerssleep_toggle_light"
        )
        assert toggle.extra_state_attributes["light_toggle_fallback"] is True
        await toggle.async_press()
        assert frames(c) == [FRAME["N111"], FRAME["N080"]]
        assert light.state is None

        report(c, "eed00000112233320100643c0000000001")
        assert light.is_on is True
    finally:
        await light.async_will_remove_from_hass()


@pytest.mark.parametrize("key", [153, 154, 169])
@pytest.mark.parametrize("report_during_write", [False, True])
@pytest.mark.parametrize("play", [True, False])
async def test_as_explicit_playback_seeds_toggle_until_newer_report(
    clock, key, report_during_write, play
):
    ctrl, c, _ = await setup(key)
    player = speaker(ctrl, c)
    initial_playing = not play
    incoming = f"eed000000000000000{int(initial_playing):02x}"
    explicit = FRAME[f"C0436-D0-playing-{int(initial_playing)}"]
    report(c, incoming)

    async def refresh_during_write(_characteristic, frame, **_kwargs):
        if frame.hex() == explicit:
            report(c, incoming)

    if report_during_write:
        c.client.write_gatt_char.side_effect = refresh_during_write
    await (player.async_media_play() if play else player.async_media_pause())
    assert player.state == ("playing" if initial_playing else "paused")

    c.client.write_gatt_char.reset_mock(side_effect=True)
    await player.async_media_play_pause()
    expected = FRAME[f"C0436-D0-playing-{int(initial_playing if report_during_write else play)}"]
    assert frames(c) == [expected] * 3 + [FRAME["N113"]] * 3 + [FRAME["N081"]]


async def test_p3_cancel_after_slow_first_burst_frame_still_releases(monkeypatch):
    ctrl, c, _ = await setup(293)
    report(c, "eed000001122333201327f803532000001")
    now = 0.0
    monkeypatch.setattr(bed, "monotonic", lambda: now)

    async def overrun(_characteristic, frame, **_kwargs):
        nonlocal now
        if frame.hex() == FRAME["N105-2"]:
            now = 1.0
            c.cancel_command.set()

    c.client.write_gatt_char.side_effect = overrun
    await ctrl.set_level("bass", 100)
    assert frames(c) == [FRAME["N105-2"], FRAME["N113"]]


async def test_as200_double_foot_toggle_clears_guard_on_next_feedback(hass, clock):
    _ctrl, c, runtime = await setup(289)
    _ambience, foot = _light_entities_for(hass, runtime)
    report(c, "eeb00000000000000000")
    await foot.async_toggle()
    await foot.async_toggle()
    with raises_key("light_state_unknown", ServiceValidationError):
        await foot.async_turn_on()
    report(c, "eeb00000000000000000")
    await foot.async_turn_on()
    assert frames(c) == [FRAME["N083"], FRAME["N078"]] * 3


@pytest.mark.parametrize(
    "first_write_ms, expected",
    [(80, [0, 100, 200, 300]), (175, [0, 175, 275]), (265, [0, 265])],
)
async def test_slow_p3_refreshes_keep_the_original_stop_deadline(first_write_ms, expected):
    ctrl, c, _ = await setup(297)
    submitted = []
    with virtual_clock() as timer:

        async def slow_write(_characteristic, frame, **_kwargs):
            submitted.append((round(timer.time() * 1000), frame.hex()))
            if len(submitted) == 1:
                await asyncio.sleep(first_write_ms / 1000)

        c.client.write_gatt_char.side_effect = slow_write
        await ctrl.move_axis("back", True, 350)

    assert submitted == [(at, FRAME["N055"]) for at in expected] + [(350, FRAME["N067"])]


@pytest.mark.parametrize("reject_at", [1, 2])
async def test_as_toggle_retry_depends_on_first_frame_delivery(clock, reject_at):
    ctrl, c, _ = await setup(153)
    player = speaker(ctrl, c)
    report(c, "eed00000000000000001")

    async def reject(_characteristic, _frame, **_kwargs):
        if len(frames(c)) == reject_at:
            raise BleakError("Rejected frame")

    c.client.write_gatt_char.side_effect = reject
    with pytest.raises(BleakError, match="Rejected frame"):
        await player.async_media_play_pause()
    assert frames(c)[-1] == FRAME["N113"]
    assert player.state == "playing"

    c.client.write_gatt_char.reset_mock(side_effect=True)
    await player.async_media_play_pause()
    expected = FRAME[f"C0436-D0-playing-{int(reject_at == 1)}"]
    assert frames(c)[0] == expected


@pytest.mark.parametrize("key", [153, 289])
@pytest.mark.parametrize("reject_at", [1, 2])
async def test_secondary_light_retry_depends_on_first_frame_delivery(hass, clock, key, reject_at):
    _ctrl, c, runtime = await setup(key)
    _main, lamp = _light_entities_for(hass, runtime)
    off, on = (
        ("eeb00000000000000000", "eeb00000000000000001")
        if key == 289
        else ("eed0000011223332000100000000000001", "eed0000011223332010100000000000001")
    )
    report(c, off)

    async def reject(_characteristic, _frame, **_kwargs):
        if len(frames(c)) == reject_at:
            raise BleakError("Rejected frame")

    c.client.write_gatt_char.side_effect = reject
    with pytest.raises(BleakError, match="Rejected frame"):
        await lamp.async_turn_on()
    if key == 153:
        assert frames(c)[-1] == FRAME["N067"]

    report(c, off)
    c.client.write_gatt_char.reset_mock(side_effect=True)
    if reject_at == 2:
        with raises_key("light_state_unknown", ServiceValidationError):
            await lamp.async_turn_on()
        report(c, on)
        await lamp.async_turn_on()
        assert not frames(c)
        return
    await lamp.async_turn_on()
    assert frames(c)[0] == (FRAME["N083"] if key == 289 else "ee01050002000000c0")
    with raises_key("light_state_unknown", ServiceValidationError):
        await lamp.async_turn_on()


@pytest.mark.parametrize("confirmed_during_write", [False, True])
async def test_ha_foot_light_requires_matching_feedback(
    hass, installed_model, confirmed_during_write
):
    ctrl, foot = await installed_model(289, "light", "foot_light")
    off = "eeb00000000000000000"
    on = "eeb00000000000000001"
    report(ctrl, off)

    async def newer_report(_characteristic, frame, **_kwargs):
        if frame.hex() == FRAME["N083"]:
            report(ctrl, on if confirmed_during_write else off)

    async def turn_on():
        await hass.services.async_call("light", "turn_on", {"entity_id": foot}, blocking=True)

    ctrl.client.write_gatt_char.side_effect = newer_report
    await turn_on()
    assert hass.states.get(foot).state == ("on" if confirmed_during_write else "off")
    if not confirmed_during_write:
        with raises_key("light_state_unknown", ServiceValidationError):
            await turn_on()
        report(ctrl, on)
    await turn_on()
    assert hass.states.get(foot).state == "on"
    assert frames(ctrl) == [FRAME["N083"], FRAME["N078"]]


@pytest.fixture
async def installed_model(
    hass, mock_bleak_client, mock_coordinator_connected, enable_custom_integrations
):
    entry = None

    async def install(key, domain, unique_id_suffix):
        nonlocal entry
        _, c = make(key)
        mock_bleak_client.services = c.client.services
        data = {
            "address": "AA:BB:CC:DD:EE:FF",
            "name": "CheersSleep",
            "bed_type": "cheerssleep",
            CONF_PRODUCT_TYPE: str(key),
            "connection_mode": "idle",
            "disable_angle_sensing": True,
        }
        data.update(_cheerssleep_settings(data))
        entry = MockConfigEntry(domain=DOMAIN, version=5, data=data)
        entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        registry = er.async_get(hass)
        entity = next(
            row
            for row in er.async_entries_for_config_entry(registry, entry.entry_id)
            if row.domain == domain and row.unique_id.endswith(unique_id_suffix)
        )
        if entity.disabled_by is not None:
            registry.async_update_entity(entity.entity_id, disabled_by=None)
            assert await hass.config_entries.async_reload(entry.entry_id)
            await hass.async_block_till_done()
        ctrl = loaded_runtime(hass, entry.entry_id).controller
        assert isinstance(ctrl, bed.CheersSleepController)
        mock_bleak_client.write_gatt_char.reset_mock()
        return ctrl, entity.entity_id

    yield install
    if entry is not None:
        await hass.config_entries.async_unload(entry.entry_id)


async def report_while_waiting_for_gatt(hass, ctrl, entity_id, domain, service, packet):
    waiting = asyncio.Event()
    original = ctrl._send

    async def send(frame, link, *, cleanup=False):
        waiting.set()
        await original(frame, link, cleanup=cleanup)

    with patch.object(ctrl, "_send", send):
        async with ctrl.ble_lock:
            call = asyncio.create_task(
                hass.services.async_call(domain, service, {"entity_id": entity_id}, blocking=True)
            )
            await asyncio.wait_for(waiting.wait(), 3)
            report(ctrl, packet)
        await call


@pytest.mark.parametrize("key", [153, 154, 169])
@pytest.mark.parametrize("report_after_submission", [False, True])
async def test_ha_playback_toggle_reads_feedback_at_first_submission(
    hass, installed_model, key, report_after_submission
):
    ctrl, player = await installed_model(key, "media_player", "cheerssleep_speaker")
    paused = "eed00000000000000000"
    report(ctrl, paused)

    async def newer_playback(_characteristic, _command, **_kwargs):
        if len(frames(ctrl)) == 1:
            report(ctrl, paused)

    if report_after_submission:
        ctrl.client.write_gatt_char.side_effect = newer_playback
    await report_while_waiting_for_gatt(
        hass, ctrl, player, "media_player", "media_play_pause", "eed00000000000000001"
    )
    assert frames(ctrl) == [FRAME["C0436-D0-playing-1"]] * 3 + [FRAME["N113"]] * 3 + [FRAME["N081"]]
    assert hass.states.get(player).state == ("paused" if report_after_submission else "playing")


@pytest.mark.parametrize(
    "suffix,off,on",
    [
        (
            "under_bed_lights",
            "eed00000112233320100643c0000000000",
            "eed00000112233320100643c0000000001",
        ),
        ("foot_light", "eeb00000000000000000", "eeb00000000000000001"),
    ],
)
async def test_ha_turn_on_skips_toggle_if_report_already_on(hass, installed_model, suffix, off, on):
    ctrl, lamp = await installed_model(289, "light", suffix)
    report(ctrl, off)
    assert hass.states.get(lamp).state == "off"
    await report_while_waiting_for_gatt(hass, ctrl, lamp, "light", "turn_on", on)
    assert hass.states.get(lamp).state == "on"
    color_and_level = ["ee02050511223300c0", "ee02050a32000000c0"]
    assert frames(ctrl) == (color_and_level if suffix == "under_bed_lights" else [])


async def test_ha_ambience_light_retries_after_first_write_rejected(hass, installed_model):
    ctrl, lamp = await installed_model(289, "light", "under_bed_lights")
    off = "eed00000112233320100643c0000000000"
    report(ctrl, off)
    ctrl.client.write_gatt_char.side_effect = BleakError("Rejected frame")
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call("light", "turn_on", {"entity_id": lamp}, blocking=True)
    assert frames(ctrl) == [FRAME["N111"]]
    assert hass.states.get(lamp).state == "off"

    ctrl.client.write_gatt_char.reset_mock(side_effect=True)
    report(ctrl, off)

    async def confirm_power(_char, command, **_kwargs):
        if command.hex() == FRAME["N080"]:
            report(ctrl, "eed00000112233320100643c0000000001")

    ctrl.client.write_gatt_char.side_effect = confirm_power
    await hass.services.async_call("light", "turn_on", {"entity_id": lamp}, blocking=True)
    assert hass.states.get(lamp).state == "on"
    assert frames(ctrl) == [
        FRAME["N111"],
        FRAME["N080"],
        "ee02050511223300c0",
        "ee02050a32000000c0",
    ]
