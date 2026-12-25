"""Stock FLEXX LINK vectors through Home Assistant setup and the shared session."""

import asyncio
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.config_entries import SOURCE_USER
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const, services
from custom_components.adjustable_bed.beds.dreamsense.controller import ALARMS
from custom_components.adjustable_bed.beds.dreamsense.flexx_link import (
    FlexxLinkController,
    select_link,
)
from custom_components.adjustable_bed.button import _button_entities_for
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.profiles.flexx_link import MUSIC_PAGE, PROFILES
from custom_components.adjustable_bed.state_keys import LIGHT_TIMER_OPTION, UNDER_BED_LIGHTS_RGB
from tests.error_helpers import raises_key
from tests.form_helpers import form_answers, options_of
from tests.test_atlas_lift import packet_info
from tests.test_config_flow import _advance_only_progress, _patch_gate
from tests.test_dreamsense import make_client, written
from tests.test_flexx_motion_runtime import notify
from tests.test_flexx_motion_runtime import runtime as motion_runtime

FRAMES = json.loads((Path(__file__).parent / "fixtures/flexx_link/action_frames.json").read_text())
NOW = datetime(2024, 1, 1, 1, tzinfo=timezone(timedelta(hours=1)))


async def runtime(hass, variant: str, route: int):
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        title="FLEXX LINK",
        data={
            CONF_ADDRESS: "11:22:33:44:55:82",
            CONF_NAME: "FLEXX LINK",
            const.CONF_BED_TYPE: const.BED_TYPE_FLEXX_LINK,
            const.CONF_PROTOCOL_VARIANT: variant,
            const.CONF_DISABLE_ANGLE_SENSING: True,
        },
    )
    entry.add_to_hass(hass)
    coord = AdjustableBedCoordinator(hass, entry)
    coord._client = make_client(route, without_response=route % 2 == 1)
    ctrl = await create_controller(coord, const.BED_TYPE_FLEXX_LINK, variant, coord.client)
    assert isinstance(ctrl, FlexxLinkController)
    coord._controller = ctrl
    ctrl._wait = AsyncMock()
    with patch(
        "custom_components.adjustable_bed.beds.dreamsense.controller.dt_util.now", return_value=NOW
    ):
        await ctrl.start_notify()
    return coord, ctrl


@pytest.mark.parametrize("route", range(6))
def test_exact_stock_gatt_roles_and_write_modes(route):
    client = make_client(route, without_response=route % 2 == 1)
    selection = select_link(client, "QSRN")
    write, notify_char = client.services[0].characteristics
    assert selection.write is write and selection.notify is notify_char
    assert selection.single is (route == 0)
    assert selection.response is (route % 2 == 0)
    if not route:
        with raises_key("dreamsense_side"):
            select_link(client, "QSRN-SH")
    notify_char.properties = ["indicate"]
    with raises_key("dreamsense_transport"):
        select_link(client, "QSRN")
    notify_char.properties = ["notify"]
    write.properties = ["write-without-response"]
    with raises_key("dreamsense_transport"):
        select_link(client, "QSRN")


def test_ordered_roles_allow_same_dialect_and_reject_a_different_encoder():
    client = make_client(1)
    write = client.services[0].characteristics.pop(0)
    client.services += make_client(2).services
    selected = select_link(client, "RFRN")
    assert selected.notify is client.services[0].characteristics[0]
    assert selected.write is client.services[1].characteristics[0]
    client.services[0].characteristics.insert(0, write)
    assert select_link(client, "RFRN").write is write
    client.services += make_client(0).services
    with raises_key("dreamsense_transport"):
        select_link(client, "RFRN")
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize(
    "variant,route",
    [
        ("RFRN", 0),
        ("RFRN", 1),
        ("S5RN", 0),
        ("S5RN", 2),
        ("QSRN", 0),
        ("QSRN", 3),
        ("QSRN-SH", 4),
        ("QSRN-SH", 5),
    ],
)
async def test_production_commands_and_model_gates(hass, variant, route):
    coord, ctrl = await runtime(hass, variant, route)
    startup = (
        ["00", "01", "01", "01"]
        if route == 0
        else [
            "6e02010071",
            "6e08010178",
            "6e0a000179",
            "6e15010185",
        ]
    )
    if variant == "RFRN":
        startup[1:1] = ["6e200c08020165920080011d", "6e200d080301360101010000e0"]
    assert written(coord) == startup
    assert ctrl.supports_clock_sync is (variant == "RFRN")
    assert bool(ctrl.controller_select_specs) is (variant == "QSRN-SH")
    assert ctrl.memory_slot_count == 1 and not ctrl.supports_single_address_pairing
    assert ctrl.massage_timer_options == [10, 20, 30]
    assert not ctrl.position_number_specs
    release = next(spec for spec in ctrl.controller_button_specs if spec.release_only)
    assert all(
        spec.hold.release_button_key == release.translation_key
        for spec in ctrl.controller_button_specs
        if spec.hold is not None
    )
    assert coord.client.write_gatt_char.await_args.kwargs["response"] is (route % 2 == 0)
    names = {action.action for action in ctrl.profile.controls}
    assert ("LumberUp" in names) is (variant != "S5RN")
    assert ("HeadAndFootUp" in names) is (variant == "S5RN")
    assert ("LightBoard" in names) is variant.startswith("QSRN")
    assert ("AntiSnoring" in names) is (variant == "RFRN")
    assert ("TVPosition" in names) is (variant == "S5RN")
    assert ("LoungePosition" in names) is (variant == "S5RN")

    framing = "nordic" if route == 0 else "left"
    for action in PROFILES[variant].controls:
        coord.client.write_gatt_char.reset_mock()
        await coord.async_execute_controller_command(
            lambda c, name=action.action: c.press(name, duration_ms=100)
        )
        expected = [FRAMES[f"{action.code:02x}"][framing]]
        if action.release:
            expected.append(FRAMES["6e"][framing])
        assert written(coord) == expected, action.action
        if action.save is not None:
            coord.client.write_gatt_char.reset_mock()
            await coord.async_execute_controller_command(
                lambda c, name=action.action: c.press(name, save=True)
            )
            assert written(coord) == [FRAMES[f"{action.save:02x}"][framing]]
    with raises_key("dreamsense_action"):
        await coord.async_execute_controller_command(
            lambda c: c.press("CoaxingSleepMode", save=True)
        )
    ctrl.on_disconnect()


async def test_short_gesture_sends_nothing_and_cancel_releases_original_side(hass):
    coord, ctrl = await runtime(hass, "QSRN-SH", 1)
    writer = coord.client.write_gatt_char
    writer.reset_mock()
    ctrl.select_side("right")
    await coord.async_execute_controller_command(lambda c: c.hold_control("HeadUp", 99))
    writer.assert_not_awaited()

    entered = asyncio.Event()
    finish = asyncio.Event()

    async def write(_char, value, **kwargs):
        if value.hex() == FRAMES["24"]["right"]:
            entered.set()
            await finish.wait()

    writer.side_effect = write
    task = asyncio.create_task(
        coord.async_execute_controller_command(lambda c: c.hold_control("HeadUp", 1000))
    )
    await asyncio.wait_for(entered.wait(), 2)
    ctrl.select_side("left")
    task.cancel()
    finish.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert written(coord) == [FRAMES["24"]["right"], FRAMES["6e"]["right"]]
    writer.reset_mock(side_effect=True)
    ctrl.select_side("right")
    await coord.async_execute_controller_command(lambda c: c.preset_memory(1))
    await coord.async_execute_controller_command(lambda c: c.program_memory(1))
    await coord.async_execute_controller_command(lambda c: c.set_massage_timer(10))
    assert written(coord) == ["6e01012e9e", "6e01012b9b", "6e01015fcf", FRAMES["6e"]["right"]]
    ctrl.on_disconnect()


async def test_live_light_gate_and_extended_light_reports_are_diagnostic_only(hass):
    coord, ctrl = await runtime(hass, "QSRN", 1)
    coord.client.write_gatt_char.reset_mock()
    assert not ctrl.supports_light_timer and ctrl.alarm_capability is None
    with raises_key("dreamsense_capability"):
        await coord.async_execute_controller_command(lambda c: c.set_light_timer("5 min"))
    assert not written(coord)
    notify(coord, "6e0e00037f")
    assert ctrl.supports_light_timer
    await coord.async_execute_controller_command(lambda c: c.set_light_timer("5 min"))
    await coord.async_execute_controller_command(lambda c: c.set_light_timer("Always on"))
    await coord.async_execute_controller_command(lambda c: c.light_settings(color=(18, 52, 86)))
    assert written(coord) == ["6e0b012ca6", "6e0bffff77", "6e0cff128b6e0d345605"]
    assert coord.controller_state[LIGHT_TIMER_OPTION] == "Always on"
    assert coord.controller_state[UNDER_BED_LIGHTS_RGB] == (18, 52, 86)
    notify(coord, "6e200b04010200ff0102a26e200a04020200010aab")
    assert ctrl.protocol_diagnostics["observations"] == {"rgb": (255, 1, 2), "light_seconds": 70}
    assert coord.controller_state[LIGHT_TIMER_OPTION] == "Always on"
    assert coord.controller_state[UNDER_BED_LIGHTS_RGB] == (18, 52, 86)
    notify(coord, "6e200e0102")
    notify(coord, "0200012c012a00645d")
    notify(coord, "6e200a01030301002aca")
    notify(coord, "6e200a01030202002bcb")
    assert ctrl.protocol_diagnostics["motor_feedback"] == {
        "notify_characteristic": coord.client.services[0].characteristics[1].uuid,
        "heights_by_type": {
            "1": {
                "height": 30.0,
                "type": 1,
                "angle": 42,
                "monitor_height": 10.0,
                "operation": 2,
            }
        },
        "angles_by_position": {
            "1": {"position": 1, "angle": 42, "operation": 3, "app_axis": "back"},
            "2": {"position": 2, "angle": 43, "operation": 2, "app_axis": "legs"},
        },
    }
    ctrl.on_disconnect()

@pytest.mark.parametrize("link", [True, False], ids=["flexx-link", "flexx-motion"])
async def test_stalled_first_motor_write_times_out_releases_and_unblocks_next_command(hass, link):
    if link:
        coord, ctrl = await runtime(hass, "QSRN-SH", 1)
    else:
        coord, ctrl = await motion_runtime(hass, "PB450-SH", 1)
    ctrl.select_side("right")
    writer = coord.client.write_gatt_char
    writer.reset_mock()
    started = asyncio.Event()
    stalled = asyncio.Event()

    async def write(_char, value, **kwargs):
        if value.hex() == FRAMES["24"]["right"]:
            started.set()
            await stalled.wait()

    writer.side_effect = write
    assert ctrl._io_timeout_s == 15
    with patch.object(type(ctrl), "_io_timeout_s", 0.03):
        motion = asyncio.create_task(
            coord.async_execute_controller_command(lambda c: c.hold_control("HeadUp", 1000))
        )
        await asyncio.wait_for(started.wait(), 2)
        ctrl.select_side("left")
        queued = asyncio.create_task(
            coord.async_execute_controller_command(
                lambda c: c.preset_memory(1), cancel_running=False
            )
        )
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(motion, 2)
        await asyncio.wait_for(queued, 2)
    assert written(coord) == [FRAMES["24"]["right"], FRAMES["6e"]["right"], FRAMES["2e"]["left"]]
    ctrl.on_disconnect()


@pytest.mark.parametrize("variant,route", [("QSRN", 0), ("QSRN", 1), ("QSRN-SH", 2)])
async def test_music_page_buttons_are_one_default_side_write_after_the_reply(
    hass, monkeypatch, variant, route
):
    from custom_components.adjustable_bed.beds.dreamsense import controller as module

    monkeypatch.setattr(module, "MUSIC_REPLY_WAIT_S", 0.01)
    coord, ctrl = await runtime(hass, variant, route)
    writer = coord.client.write_gatt_char
    writer.reset_mock()
    if variant == "QSRN-SH":
        ctrl.select_side("right")
    # QSRN's page: vibration mode and the speaker buttons, without the audio source switch.
    page = {"dreamsense_vibration": 0xD6} | {key: code for key, (_, code) in MUSIC_PAGE.items()}
    assert set(page) == {
        "dreamsense_vibration", "music_play_pause", "music_previous", "music_next",
        "music_volume_up", "music_volume_down", "music_bluetooth",
    }
    notify(coord, "6e16010187")
    assert not set(page).intersection(s.key for s in ctrl.controller_button_specs)
    with raises_key("dreamsense_capability"):
        await coord.async_execute_controller_command(lambda c: c.music("music_next"))
    writer.assert_not_awaited()

    notify(coord, "6e16010186")
    assert "music_source" not in {s.key for s in ctrl.controller_button_specs}
    # No QSRN Bluetooth audio report is documented, so it has no speaker and its key stays a button.
    assert ctrl.controller_media_player_specs == ()
    buttons = {
        button.unique_id: button
        for button in _button_entities_for(hass, coord)
        if button.unique_id is not None
    }
    framing = "nordic" if route == 0 else "left"
    for key, opcode in page.items():
        assert ctrl.controller_button_available(key)
        await buttons[coord.entity_unique_id(key)].async_press()
        assert written(coord) == [FRAMES[f"{opcode:02x}"][framing]]
        writer.reset_mock()
    with raises_key("dreamsense_capability"):
        await coord.async_execute_controller_command(lambda c: c.music("music_source"))

    # A new connection's press waits for that connection's reply.
    ctrl.on_disconnect()
    await ctrl.start_notify()
    writer.reset_mock()
    with raises_key("dreamsense_capability"):
        await coord.async_execute_controller_command(lambda c: c.music("music_next"))
    writer.assert_not_awaited()
    ctrl.on_disconnect()


@pytest.mark.parametrize("variant", ["RFRN", "S5RN"])
async def test_only_qsrn_has_the_music_page(hass, variant):
    coord, ctrl = await runtime(hass, variant, 1)
    coord.client.write_gatt_char.reset_mock()
    notify(coord, "6e16010186")
    keys = {spec.key for spec in ctrl.controller_button_specs}
    assert not {*MUSIC_PAGE, "dreamsense_vibration"} & keys
    with raises_key("dreamsense_capability"):
        await coord.async_execute_controller_command(lambda c: c.music("music_bluetooth"))
    coord.client.write_gatt_char.assert_not_awaited()
    ctrl.on_disconnect()


async def test_rfrn_adds_changes_and_turns_off_a_weekday_alarm(hass, monkeypatch):
    """Product field 0x38 (clock) and 0x3c (weekday alarms) are true for RFRN alone."""
    monkeypatch.setattr("custom_components.adjustable_bed.beds.richmat.alarms.LIST_SETTLE_S", 0)
    monkeypatch.setattr("custom_components.adjustable_bed.beds.dreamsense.controller.ALARM_REFRESH_MS", 0)
    coord, ctrl = await runtime(hass, "RFRN", 1)
    await services.async_register_services(hass)
    writer = coord.client.write_gatt_char
    writer.reset_mock()

    async def set_alarm(**fields):
        await hass.services.async_call(
            const.DOMAIN, "set_alarm", {"device_id": ["link"], **fields}, blocking=True
        )

    request = {"enabled": True, "time": "07:30:00", "wake_action": "zero_g", "weekdays": ["monday"]}
    listing, row = "6e2008050100009c", "6e200d0501020100071e45818f"
    with (
        patch(
            "custom_components.adjustable_bed.services._resolve_sided_targets",
            return_value=([(coord, "both")], []),
        ),
        patch(
            "custom_components.adjustable_bed.beds.dreamsense.controller.dt_util.now",
            return_value=NOW,
        ),
    ):
        with raises_key("dreamsense_capability"):
            await set_alarm(**request)
        writer.assert_not_awaited()
        notify(coord, "6e09010078")
        await hass.async_block_till_done(wait_background_tasks=True)
        writer.reset_mock()
        assert ctrl.alarm_capability is not None and ctrl.alarm_capability.weekdays

        # The bed lists alarm 1 again, so the new one takes slot 2.
        async def reply(_char, data, **_kwargs):
            if data.hex() == listing:
                notify(coord, row)

        writer.side_effect = reply
        await set_alarm(**request)
        assert written(coord) == [
            listing, "6e200d0501010200071e45818f", listing,
        ]
        writer.reset_mock()
        await set_alarm(enabled=False, slot=1)
        assert written(coord) == [
            listing, "6e200d0501010100071e45808d", listing,
        ]
    ctrl.on_disconnect()


@pytest.mark.parametrize("variant", ["S5RN", "QSRN", "QSRN-SH"])
async def test_products_without_wake_positions_have_no_alarm_or_clock(hass, variant):
    coord, ctrl = await runtime(hass, variant, 1)
    coord.client.write_gatt_char.reset_mock()
    notify(coord, "6e09010078")
    await hass.async_block_till_done(wait_background_tasks=True)
    assert ctrl.alarm_capability is None and not ctrl.supports_clock_sync
    assert not ctrl.controller_button_available("dreamsense_refresh_alarms")
    with raises_key("dreamsense_capability"):
        await coord.async_execute_controller_command(lambda c: c.query_alarms())
    coord.client.write_gatt_char.assert_not_awaited()
    ctrl.on_disconnect()


async def test_repeat_alarm_refresh_returns_before_replies_and_deletes_observed_rows(hass):
    coord, ctrl = await runtime(hass, "RFRN", 1)
    await services.async_register_services(hass)
    coord.client.write_gatt_char.reset_mock()
    notify(coord, "6e09010078")
    await hass.async_block_till_done(wait_background_tasks=True)
    assert written(coord) == ["6e2008050100009c"]
    coord.client.write_gatt_char.reset_mock()
    assert ctrl.controller_button_available("dreamsense_refresh_alarms")

    notify(coord, "6e200d0501020100071e45111f")
    assert ctrl.protocol_diagnostics["next_alarm_number"] == 2
    await coord.async_execute_controller_command(lambda c: c.query_alarms())
    assert written(coord) == ["6e2008050100009c"]
    assert coord.controller_state[ALARMS] == {}
    # The bed still has the alarm until its list says otherwise.
    assert ctrl.protocol_diagnostics["next_alarm_number"] == 2

    # A report cannot insert a row. A list row for ID zero is ordinary data.
    notify(coord, "6e200d0501030300071e451122")
    assert coord.controller_state[ALARMS] == {}
    notify(coord, "6e200d0501020000071e45111e")
    assert set(coord.controller_state[ALARMS]) == {"0"}
    notify(coord, "6e200d0501020300071e451121")
    identity = ctrl.validate_record(3)
    notify(coord, "6e200d0501020300071e451121")
    assert ctrl.validate_record(3) == identity
    # Equality includes the reserved byte, even for the same alarm ID.
    notify(coord, "6e200d0501020301071e451122")
    rows = ctrl.protocol_diagnostics["alarm_rows"]
    assert [(row["id"], row["reserved"]) for row in rows] == [(0, 0), (3, 0), (3, 1)]
    assert ctrl.validate_record(3) != identity
    current = ctrl.validate_record(3)
    notify(coord, "6e200d0501030300071f451123")
    assert coord.controller_state[ALARMS]["3"]["minute"] == 31
    assert ctrl.validate_record(3) != current
    with raises_key("dreamsense_alarm_record"):
        await coord.async_execute_controller_command(
            lambda c: c.delete_alarm(3, current)
        )

    notify(coord, "6e200d0501020100071e45111f")
    assert ctrl.protocol_diagnostics["next_alarm_number"] == 2
    with patch(
        "custom_components.adjustable_bed.services._resolve_sided_targets",
        return_value=([(coord, "both")], []),
    ):
        await hass.services.async_call(
            const.DOMAIN, "dreamsense_delete_alarm",
            {"device_id": ["link"], "alarm_number": 3}, blocking=True,
        )
    assert written(coord) == ["6e2008050100009c", "6e200805020103a1"]
    assert set(coord.controller_state[ALARMS]) == {"0", "1"}
    ctrl.on_disconnect()
    await ctrl.start_notify()
    notify(coord, "6e09010078 6e200d0501020300071e451121")
    assert ctrl.validate_record(3) != identity
    await hass.async_block_till_done(wait_background_tasks=True)
    ctrl.on_disconnect()


@pytest.mark.parametrize("route,valid", [(1, True), (0, False)])
async def test_manual_setup_checks_split_head_roles_without_writes(
    hass, enable_custom_integrations, route, valid
):
    manager = hass.config_entries.flow
    user = await manager.async_init(const.DOMAIN, context={"source": SOURCE_USER})
    app = await manager.async_configure(user["flow_id"], {CONF_ADDRESS: "select_by_app"})
    assert app["step_id"] == "select_app"
    assert "FLEXX LINK" in options_of(app["data_schema"].schema[const.CONF_BED_TYPE])
    info = packet_info("Receiver", "xQRRM123")
    detection = detect_bed_type_detailed(info)
    assert detection.bed_type != const.BED_TYPE_FLEXX_LINK
    assert const.BED_TYPE_FLEXX_LINK not in (detection.ambiguous_types or ())
    device = await manager.async_configure(
        app["flow_id"], {const.CONF_BED_TYPE: const.BED_TYPE_FLEXX_LINK}
    )
    manual = await manager.async_configure(device["flow_id"], {CONF_ADDRESS: "manual_entry"})
    profile = await manager.async_configure(manual["flow_id"], {CONF_ADDRESS: info.address})
    assert profile["step_id"] == "profile_questions"
    settings = await manager.async_configure(
        profile["flow_id"], {const.CONF_PROTOCOL_VARIANT: "QSRN-SH"}
    )
    assert settings["step_id"] == "finish_settings"
    client = make_client(route)
    client.disconnect = AsyncMock(side_effect=lambda: setattr(client, "is_connected", False))
    with (
        patch.object(AdjustableBedConfigFlow, "_verification_possible", return_value=True),
        _patch_gate("hci0", -53),
        patch("bleak_retry_connector.establish_connection", AsyncMock(return_value=client)),
    ):
        progress = await manager.async_configure(settings["flow_id"], form_answers(settings))
        result = await _advance_only_progress(hass, progress)
    assert result["step_id"] == "verify_connection"
    client.start_notify.assert_not_awaited()
    client.write_gatt_char.assert_not_awaited()
    client.disconnect.assert_awaited_once()
    assert (
        "The app's connection type is available"
        in result["description_placeholders"]["capabilities"]
    ) is valid
    if not valid:
        assert options_of(result["data_schema"].schema["action"]) == ["retry", "change_app"]
    else:
        with patch(
            "custom_components.adjustable_bed.async_setup_entry", AsyncMock(return_value=True)
        ):
            created = await manager.async_configure(result["flow_id"], form_answers(result))
            await hass.async_block_till_done()
        assert created["data"][const.CONF_BED_TYPE] == const.BED_TYPE_FLEXX_LINK
        assert created["data"][const.CONF_PROTOCOL_VARIANT] == "QSRN-SH"
        assert created["data"][const.CONF_MOTOR_COUNT] == 3
