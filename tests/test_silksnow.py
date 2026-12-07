"""S&S native controls, accepted catalog overrides and physical-link ownership."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.exceptions import ServiceValidationError

from custom_components.adjustable_bed.alarm import AlarmRequest
from custom_components.adjustable_bed.beds.casper_base.controller import (
    CASPER_BASE_MUSIC_BLUETOOTH,
    CasperBaseController,
)
from custom_components.adjustable_bed.beds.casper_base.silksnow import (
    Receive,
    SilkSnowController,
    decode,
)
from custom_components.adjustable_bed.beds.hush_base.controller import HushBaseController
from custom_components.adjustable_bed.card import CARD_AUDIO
from custom_components.adjustable_bed.codec import richmat as codec
from custom_components.adjustable_bed.pairing import supports_single_address_pairing
from custom_components.adjustable_bed.profiles.silksnow import (
    ACTIONS,
    PROFILES,
)
from tests.alarm_helpers import call_set_alarm
from tests.error_helpers import raises_key
from tests.test_casper_base import char, frames, make
from tests.test_silksnow_vectors import FROZEN


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    real = asyncio.sleep

    async def sleep(_):
        await real(0)

    monkeypatch.setattr(asyncio, "sleep", sleep)


def bed(model="slikpremier", *, transport=1):
    _, c = make(transport=transport)
    ctrl = SilkSnowController(c, product=model)
    c.controller = ctrl
    return ctrl, c


def native_runtime(ctrl, c):
    c.capability_controller = ctrl
    c.entity_side = c.controller_side = None
    c.device_info = {}
    c.entity_unique_id.side_effect = lambda key: "silksnow_" + key

    async def dispatch(command, **_kwargs):
        await command(ctrl)

    c.async_execute_controller_command = AsyncMock(side_effect=dispatch)


@pytest.mark.parametrize("model", ["slikenhanced", "slikpremier"])
async def test_native_first_white_turn_on_chooses_white_without_assumed_power(model):
    from custom_components.adjustable_bed.light import LIGHT_DESCRIPTION, AdjustableBedLight
    from custom_components.adjustable_bed.state_keys import UNDER_BED_LIGHTS_ON

    ctrl, c = bed(model)
    native_runtime(ctrl, c)
    await ctrl.start_notify()
    ctrl.events["light_available"] = {}
    c.client.write_gatt_char.reset_mock()
    light = AdjustableBedLight(c, LIGHT_DESCRIPTION)
    light.async_write_ha_state = MagicMock()
    await light.async_turn_on()
    assert frames(c) == [codec.rgb(255, 255, 255).hex()]
    assert ctrl.current_light_rgb_color == (255, 255, 255)
    assert c.controller_state.get(UNDER_BED_LIGHTS_ON) is None


async def test_alarm_refresh_and_model_use_their_native_meaningful_surfaces():
    from homeassistant.const import EntityCategory

    from custom_components.adjustable_bed.button import ControllerActionButton

    ctrl, c = bed("nisconup300")
    native_runtime(ctrl, c)
    refresh = next(
        spec for spec in ctrl.controller_button_specs if spec.key == "silksnow_alarm_refresh"
    )
    button = ControllerActionButton(c, refresh)
    assert button.entity_category is EntityCategory.DIAGNOSTIC
    assert not button.entity_registry_enabled_default
    assert not ctrl.controller_state_sensor_specs[0].attribute_keys
    ctrl.events["rgb_timer"] = {"minutes": 104}
    assert ctrl.protocol_diagnostics["events"] == ctrl.events


async def test_native_white_color_is_reused_without_inventing_power():
    from custom_components.adjustable_bed.light import LIGHT_DESCRIPTION, AdjustableBedLight
    from custom_components.adjustable_bed.state_keys import UNDER_BED_LIGHTS_ON

    ctrl, c = bed("slikenhanced")
    native_runtime(ctrl, c)
    await ctrl.start_notify()
    ctrl.events["light_available"] = {}
    c.client.write_gatt_char.reset_mock()
    light = AdjustableBedLight(c, LIGHT_DESCRIPTION)
    light.async_write_ha_state = MagicMock()
    await light.async_turn_on(rgb_color=(18, 52, 86))
    light._handle_light_state(c.controller_state)
    assert light.rgb_color == ctrl.current_light_rgb_color == (18, 52, 86)
    assert c.controller_state.get(UNDER_BED_LIGHTS_ON) is None
    await light.async_turn_on()
    assert frames(c) == ["6e0cff128b6e0d345605"] * 2


@pytest.mark.parametrize("model,option", [("slikenhanced", "7.5 min"), ("nisconup355b", "300 min")])
async def test_native_timer_publishes_sent_and_received_options(model, option):
    from custom_components.adjustable_bed.beds.casper_base.protocol import Event
    from custom_components.adjustable_bed.select import (
        LIGHT_TIMER_DESCRIPTION,
        AdjustableBedControllerStateSelect,
    )

    ctrl, c = bed(model)
    native_runtime(ctrl, c)
    await ctrl.start_notify()
    ctrl.events["light_available"] = {}
    timer = AdjustableBedControllerStateSelect(c, LIGHT_TIMER_DESCRIPTION, ctrl.light_timer_options)
    await timer.async_select_option(option)
    assert timer.current_option == option
    if ctrl.product[7]:
        ctrl._consume(Event("rgb_timer", {"minutes": 390}))
        assert timer.current_option == "390 min"
        ctrl._consume(Event("rgb_timer", {"minutes": 301}))
        assert timer.current_option is None
    ctrl.on_disconnect()
    assert timer.current_option is None


async def test_literal_timer_reply_retains_artifact_directional_encoding():
    from custom_components.adjustable_bed.select import (
        LIGHT_TIMER_DESCRIPTION,
        AdjustableBedControllerStateSelect,
    )

    ctrl, c = bed("nisconup355b")
    native_runtime(ctrl, c)
    await ctrl.start_notify()
    ctrl.events["light_available"] = {}
    timer = AdjustableBedControllerStateSelect(c, LIGHT_TIMER_DESCRIPTION, ctrl.light_timer_options)
    await timer.async_select_option("300 min")
    assert timer.current_option == "300 min"
    data = bytes.fromhex("6e200a04020200012ccd")
    assert decode(data).values["minutes"] == 104
    c.client.start_notify.call_args.args[1](ctrl._link.notify, bytearray(data))
    assert timer.current_option is None


async def test_empty_alarm_refresh_removes_old_published_records():
    from custom_components.adjustable_bed.beds.casper_base.controller import CASPER_BASE_ALARMS
    from custom_components.adjustable_bed.beds.casper_base.protocol import Event

    ctrl, c = bed("nisconup300")
    await ctrl.start_notify()
    ctrl.events["clock_available"] = {}
    alarm = {"id": 1, "hour": 7, "minute": 30, "mode": 69, "mask": 130}
    ctrl._consume(Event("alarm_list", alarm))
    ctrl._publish()
    assert c.controller_state[CASPER_BASE_ALARMS] == [alarm]
    await ctrl.refresh_alarms()
    assert ctrl.alarms == c.controller_state[CASPER_BASE_ALARMS] == []


@pytest.mark.parametrize("kind", ["color", "timer"])
@pytest.mark.parametrize("delivery", ["unsent", "cancelled", "replaced"])
async def test_sent_light_settings_follow_delivery_and_original_link(kind, delivery):
    from custom_components.adjustable_bed import command_scheduler as scheduler
    from custom_components.adjustable_bed.state_keys import LIGHT_TIMER_OPTION, UNDER_BED_LIGHTS_RGB

    ctrl, c = bed("slikenhanced")
    await ctrl.start_notify()
    ctrl.events["light_available"] = {}
    c.client.write_gatt_char.reset_mock()
    key, value = (
        (UNDER_BED_LIGHTS_RGB, (18, 52, 86)) if kind == "color" else (LIGHT_TIMER_OPTION, "7.5 min")
    )

    async def send():
        context = scheduler.CommandContext(
            scheduler_token=object(),
            cancel_event=c.cancel_command,
            admitted_stop_epoch=0,
            intent_id="silksnow-setting",
            kind=scheduler.CommandKind.COMMAND,
            group_id=None,
            resources=frozenset({"*"}),
        )
        token = scheduler._CURRENT_COMMAND_CONTEXT.set(context)
        try:
            if kind == "color":
                await ctrl.set_light_color((18, 52, 86))
            else:
                await ctrl.set_light_timer("7.5 min")
        finally:
            scheduler._CURRENT_COMMAND_CONTEXT.reset(token)

    if delivery == "unsent":
        c.cancel_command.set()
        await send()
        assert frames(c) == []
    else:
        entered, acknowledged = asyncio.Event(), asyncio.Event()

        async def write(*_args, **_kwargs):
            entered.set()
            await acknowledged.wait()

        c.client.write_gatt_char.side_effect = write
        task = asyncio.create_task(send())
        await asyncio.wait_for(entered.wait(), 2)
        if delivery == "cancelled":
            task.cancel()
        else:
            c.client = MagicMock(is_connected=True)
            ctrl.on_disconnect()
        acknowledged.set()
        if delivery == "cancelled":
            with pytest.raises(asyncio.CancelledError):
                await task
        else:
            await task
    assert c.controller_state.get(key) == (value if delivery == "cancelled" else None)


@pytest.mark.parametrize("key", PROFILES)
def test_exact_accepted_product_membership_and_overrides(key):
    ctrl, c = bed(key)
    raw = FROZEN["products"][key]
    assert ctrl.product[0] == raw[0]
    assert list(ctrl.product[6:]) == raw[6:]
    for group, details in zip(ctrl.product[1:6], raw[1:6], strict=True):
        assert [list(ACTIONS[i]) for i in group] == [
            [x["action"].removeprefix("deviceFunctionItem"), x["opcode"], x["long_opcode"]]
            for detail in details
            for x in FROZEN["commands"]
            if x["detail"] == detail
        ]
    assert supports_single_address_pairing("silksnow", key) == raw[11]
    assert not ctrl.supports_single_address_pairing
    assert not frames(c)
    # The music page belongs to the products with the music flag.
    assert any(spec.key.startswith("casper_music_page_") for spec in ctrl.controller_button_specs) is raw[8]
    for spec in ctrl.controller_button_specs:
        if spec.key.startswith("silksnow_") and spec.key not in (
            "silksnow_alarm_refresh", "silksnow_sleep_soothing"
        ):
            assert spec.card.section == "lighting"


@pytest.mark.parametrize("transport", range(6))
async def test_six_gatt_routes_initialize_and_send_exact_premier_overrides(transport):
    ctrl, c = bed(transport=transport)
    await ctrl.start_notify()
    assert frames(c) == (
        ["00", "01", "01", "01"] if transport == 0
        else ["6e02010071", "6e08010178", "6e0a000179", "6e15010185"]
    )
    c.client.write_gatt_char.reset_mock()
    for method in (ctrl.move_head_up, ctrl.move_back_up, ctrl.move_legs_up):
        await method()
    expected = [op for code in (0x3F, 0x24, 0x26) for op in [code] * 3 + [0x6E]]
    assert frames(c) == [codec.function(op, single=transport == 0).hex() for op in expected]
    assert all(call.kwargs["response"] is False for call in c.client.write_gatt_char.call_args_list)


async def test_nullable_writer_and_stored_encoding_are_independent():
    ctrl, c = bed(transport=0)
    raw_service = c.client.services[0]
    unknown = SimpleNamespace(
        uuid="00000000-0000-0000-0000-000000000001",
        characteristics=[char(codec.TRANSPORTS["w1"].write_uuid, "write"), char("other", "notify")],
    )
    c.client.services = [unknown, raw_service, unknown]
    await ctrl.start_notify()
    assert ctrl._write_char is raw_service.characteristics[0]
    assert ctrl._notify_char is unknown.characteristics[1]
    assert frames(c) == ["6e02010071", "6e08010178", "6e0a000179", "6e15010185"]
    ctrl.on_disconnect()
    c.client.services = [unknown]
    c.client.write_gatt_char.reset_mock()
    with pytest.raises(ServiceValidationError, match="writable"):
        await ctrl.start_notify()
    assert not frames(c)


async def test_cancel_before_attempt_sends_no_cleanup():
    ctrl, c = bed()
    await ctrl.start_notify()
    c.client.write_gatt_char.reset_mock()
    c.cancel_command.set()
    await ctrl.move_back_up()
    assert not frames(c)


async def test_move_cancel_releases_only_original_link():
    ctrl, c = bed()
    await ctrl.start_notify()
    old = c.client
    old.write_gatt_char.reset_mock()

    async def replace_link(*args, **kwargs):
        ctrl.on_disconnect()
        c.client = SimpleNamespace(is_connected=True, write_gatt_char=AsyncMock())
        raise asyncio.CancelledError

    old.write_gatt_char.side_effect = replace_link
    with pytest.raises(asyncio.CancelledError):
        await ctrl.move_back_up()
    assert len(old.write_gatt_char.call_args_list) == 1
    c.client.write_gatt_char.assert_not_called()


async def test_task_cancel_releases_attempted_side_with_fresh_event():
    ctrl, c = bed()
    await ctrl.start_notify()
    c.client.write_gatt_char.reset_mock()
    first = True

    async def cancel(*args, **kwargs):
        nonlocal first
        if first:
            first = False
            c.cancel_command.set()
            raise asyncio.CancelledError

    c.client.write_gatt_char.side_effect = cancel
    with pytest.raises(asyncio.CancelledError):
        await ctrl.move_back_up()
    assert frames(c) == ["6e01002493", "6e01006edd"]


@pytest.mark.parametrize("model", ["slikenhanced", "hushs375", "niscobaseplus"])
async def test_text_controls_keep_short_and_null_long_gestures(model):
    ctrl, c = bed(model)
    await ctrl.start_notify()
    assert "MassageModeChange" in ctrl.held_control_options
    assert ("FanWaveMode" in ctrl.held_control_options) is (model == "niscobaseplus")
    for action in ctrl.held_control_options:
        c.client.write_gatt_char.reset_mock()

        async def elapsed(coro, timeout):
            coro.close()
            assert timeout == 3
            raise TimeoutError

        with patch("asyncio.wait_for", side_effect=elapsed):
            await ctrl.hold_control(action, 3001)
        assert frames(c) == ["6e0100006f"]
        c.client.write_gatt_char.reset_mock()
        c.cancel_command.set()
        await ctrl.hold_control(action, 1000)
        assert frames(c) == [codec.function(ctrl.actions[action][0]).hex()]
        c.cancel_command.clear()


@pytest.mark.parametrize(
    "action,raw,left",
    [
        ("MassageHeadInstensityStrengthen", "4c", "6e01004cbb"),
        ("MassageFootInstensityStrengthen", "4e", "6e01004ebd"),
        ("Fan1InstensityStrengthen", "8a", "6e01008af9"),
        ("Fan2InstensityStrengthen", "8b", "6e01008bfa"),
    ],
)
@pytest.mark.parametrize("transport", [0, 1])
async def test_accessory_step_sends_its_own_stop(action, raw, left, transport):
    ctrl, c = bed("niscobaseplus", transport=transport)
    await ctrl.start_notify()
    c.client.write_gatt_char.reset_mock()
    await ctrl.async_perform_casper_base_action(action)
    assert frames(c) == ([raw, "6e"] if transport == 0 else [left, "6e01006edd"])


@pytest.mark.parametrize("transport,recall", [(0, "86"), (1, "6e010086f5")])
async def test_nxc450g_sleep_soothing_is_a_direct_recall_without_save(transport, recall):
    ctrl, c = bed("nisconxc450g", transport=transport)
    await ctrl.start_notify()
    c.client.write_gatt_char.reset_mock()
    (spec,) = (s for s in ctrl.controller_button_specs if s.key == "silksnow_sleep_soothing")
    await spec.press_fn(ctrl)
    assert frames(c) == [recall]
    with raises_key("silksnow_action"):
        await ctrl.async_perform_casper_base_action("CoaxingSleepMode", save=True)
    assert frames(c) == [recall]
    core, _ = bed("slikcore")
    assert all(s.key != spec.key for s in core.controller_button_specs)


async def test_native_buttons_memory_and_timer_route_to_real_actions():
    ctrl, c = bed("slikenhanced")
    await ctrl.start_notify()
    c.client.write_gatt_char.reset_mock()
    await ctrl.program_memory(1)
    await ctrl.preset_memory(1)
    await ctrl.set_massage_timer(10)
    for spec in ctrl.controller_button_specs:
        if spec.key == "casper_tvposition":
            await spec.press_fn(ctrl)
    assert frames(c) == ["6e01002b9a", "6e01002e9d", "6e01005fce", "6e010058c7"]


@pytest.mark.parametrize("rgb", [False, True])
async def test_native_light_builders_require_fresh_live_permission(rgb):
    ctrl, c = bed("nisconup355b" if rgb else "slikenhanced")
    await ctrl.start_notify()
    c.client.write_gatt_char.reset_mock()
    with pytest.raises(ServiceValidationError, match="reported"):
        await ctrl.set_light_color((18, 52, 86))
    ctrl.events["light_available"] = {}
    await ctrl.set_light_color((18, 52, 86))
    await ctrl.set_light_timer("300 min" if rgb else "7.5 min")
    await ctrl.lights_off()
    assert frames(c) == (
        ["6e0b20040101001234563b", "6e0a2004020100012ccc", "6e09200404010000a0"]
        if rgb
        else ["6e0cff128b6e0d345605", "6e0b01c23c", "6e010075e4"]
    )
    if rgb:
        c.client.write_gatt_char.reset_mock()
        await ctrl.light_effect("scroll")
        assert frames(c) == ["6e0a20040501000204a8"]
    ctrl.on_disconnect()
    await ctrl.start_notify()
    c.client.write_gatt_char.reset_mock()
    with pytest.raises(ServiceValidationError, match="reported"):
        await ctrl.lights_off()
    assert not frames(c)


async def test_native_set_alarm_cancel_and_reconnect_permission(hass):
    ctrl, c = bed("nisconup300")
    await ctrl.start_notify()
    ctrl.events["clock_available"] = {}
    c.client.write_gatt_char.reset_mock()
    await call_set_alarm(
        hass, ctrl, {"enabled": False, "slot": 2}, side="both", bed_type="silksnow"
    )
    assert frames(c) == ["6e082005020102a0"]
    request = AlarmRequest(enabled=False, slot=2, reference_time=datetime.now(UTC))
    await ctrl.check_alarm(request)
    ctrl.on_disconnect()
    await ctrl.start_notify()
    c.client.write_gatt_char.reset_mock()
    with pytest.raises(ServiceValidationError, match="Refresh"):
        await ctrl.configure_alarm(request)
    assert not frames(c)
    with raises_key("alarm_wake_action_not_supported"):
        ctrl.validate_alarm(AlarmRequest(enabled=True, reference_time=request.reference_time))


@pytest.mark.parametrize("model", ("slikcore", "slikenhanced", "slikpremier", "casperpro"))
def test_normal_presets_do_not_enable_alarm_creation(model):
    ctrl, _ = bed(model)
    assert "ZeroGravity" in ctrl.actions
    assert ctrl.alarm_capability.wake_actions == ()
    with raises_key("silksnow_alarm_selection"):
        ctrl.validate_alarm(AlarmRequest(
            enabled=True, wake_action="zero_g", reference_time=datetime.now(UTC),
        ))


@pytest.mark.parametrize("transport", (0, 1))
async def test_legacy_alarm_uses_wake_list_and_preserves_selected_occurrence(transport):
    ctrl, c = bed("niscobaseplus", transport=transport)
    await ctrl.start_notify()
    notify_char, notify = c.client.start_notify.call_args.args
    notify(notify_char, bytearray.fromhex("6e09010078"))
    c.client.write_gatt_char.reset_mock()
    async def reply(_, data, **kwargs):
        if data.hex() == "6e060145ba":
            notify(notify_char, bytearray.fromhex("6e07010177"))

    c.client.write_gatt_char.side_effect = reply
    start = datetime(2026, 11, 27, 7, 0, 59, tzinfo=UTC)
    alarm = AlarmRequest(enabled=True, hour=12, wake_action="zero_g", reference_time=start)
    with patch(
        "custom_components.adjustable_bed.beds.casper_base.silksnow.dt_util.now",
        return_value=start.replace(minute=1, second=0),
    ):
        await ctrl.configure_alarm(alarm)
    assert frames(c) == ["6e052b009e", "6e060145ba"]


@pytest.mark.parametrize("transport", [0, 1])
@pytest.mark.parametrize(
    "saved_mode,high",
    [
        ("ControlBoxLock", "6e060184f9"),
        ("SyncOn", "6e0601bc31"),
        ("SyncOff", "6e0601bd32"),
        ("ExitLimit", "6e06010075"),
        ("PillowUp", "6e060141b6"),
    ],
)
async def test_legacy_restore_is_local_until_explicit_resave(hass, transport, saved_mode, high):
    ctrl, c = bed("niscobaseplus", transport=transport)
    stamp = datetime(2026, 11, 27, 12, 0, tzinfo=UTC)
    legacy = {"type": f"deviceFunctionItem{saved_mode}", "clockDateTime": int(stamp.timestamp() * 1000)}
    ctrl.restore_persisted_app_state({"legacy_alarm": legacy})
    assert ctrl.persisted_app_state == {"legacy_alarm": legacy}
    assert not frames(c)
    assert saved_mode not in ctrl.actions
    await ctrl.start_notify()
    notify_char, notify = c.client.start_notify.call_args.args
    notify(notify_char, bytearray.fromhex("6e09010078"))
    c.client.write_gatt_char.reset_mock()
    c.save_app_state.reset_mock()

    async def reply(_, data, **kwargs):
        if data.hex() == high:
            notify(notify_char, bytearray.fromhex("6e07010177"))

    c.client.write_gatt_char.side_effect = reply
    later = datetime(2026, 11, 27, 9, 0, tzinfo=UTC)
    with patch("homeassistant.util.dt.now", return_value=later):
        await call_set_alarm(
            hass, ctrl, {"enabled": True, "time": "14:00:00", "wake_action": "last_saved"},
            bed_type="silksnow",
        )

    assert frames(c) == ["6e052c009f", high]
    c.save_app_state.assert_called_once_with(ctrl)
    legacy["clockDateTime"] = int(stamp.replace(hour=14).timestamp() * 1000)
    assert ctrl.persisted_app_state == {"legacy_alarm": legacy}


async def test_legacy_confirmation_round_trips_and_cancel_clears_saved_mode():
    ctrl, c = bed("hushl400")
    await ctrl.start_notify()
    notify_char, notify = c.client.start_notify.call_args.args
    notify(notify_char, bytearray.fromhex("6e09010078"))

    async def reply(_, data, **kwargs):
        if data.hex() == "6e060130a5":
            notify(notify_char, bytearray.fromhex("6e07010177"))
        elif data.hex() == "6e06000074":
            notify(notify_char, bytearray.fromhex("6e07010278"))

    c.client.write_gatt_char.side_effect = reply
    start = datetime(2026, 11, 27, 7, 0, tzinfo=UTC)
    alarm = AlarmRequest(enabled=True, hour=12, wake_action="memory_3", reference_time=start)
    with patch("homeassistant.util.dt.now", return_value=start):
        await ctrl.configure_alarm(alarm)
    stored = ctrl.persisted_app_state
    assert stored == {"legacy_alarm": {
        "type": "deviceFunctionItemMemoryPosition3",
        "clockDateTime": int(start.replace(hour=12).timestamp() * 1000),
    }}
    restored, restored_coordinator = bed("hushl400")
    restored.restore_persisted_app_state(stored)
    assert restored.persisted_app_state == stored
    assert not frames(restored_coordinator)

    await ctrl.configure_alarm(AlarmRequest(enabled=False, reference_time=start))
    assert ctrl.persisted_app_state == {"legacy_alarm": None}
    assert frames(c)[-2:] == ["6e05000073", "6e06000074"]


async def test_legacy_alarm_keeps_old_mode_if_save_is_unconfirmed(monkeypatch):
    ctrl, c = bed("hushl500")
    original = {"type": "deviceFunctionItemTVPosition", "clockDateTime": 1200}
    ctrl.restore_persisted_app_state({"legacy_alarm": {**original, "clockDateTime": 1200.75}})
    await ctrl.start_notify()
    ctrl.events["clock_available"] = {}
    c.client.write_gatt_char.reset_mock()
    monkeypatch.setattr("custom_components.adjustable_bed.beds.casper_base.silksnow.LEGACY_ACK_WAIT_S", 0)
    start = datetime(2026, 11, 27, 7, 0, tzinfo=UTC)
    with patch("homeassistant.util.dt.now", return_value=start):
        await ctrl.configure_alarm(AlarmRequest(
            enabled=True, hour=12, wake_action="zero_g", reference_time=start,
        ))
    assert frames(c) == ["6e052c009f", "6e060145ba"]
    assert ctrl.persisted_app_state == {"legacy_alarm": original}
    c.save_app_state.assert_not_called()


@pytest.mark.parametrize("mode", [None, "deviceFunctionItemNone", "deviceFunctionItemAdjustVolume"])
def test_restored_empty_and_excluded_modes_cannot_be_resaved(mode):
    ctrl, c = bed("niscobaseplus")
    ctrl.restore_persisted_app_state({"legacy_alarm": {"type": mode}})
    assert not frames(c)
    with raises_key("silksnow_alarm_no_saved_mode"):
        ctrl.validate_alarm(AlarmRequest(
            enabled=True, wake_action="last_saved", reference_time=datetime.now(UTC),
        ))


@pytest.mark.parametrize("state", [
    {"type": 194},
    {"type": "deviceFunctionItemControlboxlock"},
    {"type": "deviceFunctionItemTVPosition", "repeatType": "daily"},
])
def test_invalid_saved_legacy_alarm_is_rejected(state):
    ctrl, c = bed("niscobaseplus")
    with pytest.raises(ValueError, match="Invalid saved"):
        ctrl.restore_persisted_app_state({"legacy_alarm": state})
    assert ctrl.persisted_app_state == {"legacy_alarm": None}
    assert not frames(c)


async def test_repeating_alarm_requires_explicit_slot_and_current_permission(hass):
    ctrl, c = bed("nisconup300")
    await ctrl.start_notify()
    c.client.write_gatt_char.reset_mock()
    payload = {"enabled": True, "time": "07:30:00", "wake_action": "zero_g"}
    with raises_key("silksnow_alarm_slot"):
        await call_set_alarm(hass, ctrl, payload, bed_type="silksnow")
    with raises_key("alarm_refresh_needed"):
        await call_set_alarm(hass, ctrl, {**payload, "slot": 1}, bed_type="silksnow")
    assert not frames(c)

    notify_char, notify = c.client.start_notify.call_args.args
    notify(notify_char, bytearray.fromhex("6e09010078"))
    await call_set_alarm(
        hass, ctrl, {**payload, "slot": 1, "weekdays": ["monday", "sunday"]}, bed_type="silksnow"
    )
    await call_set_alarm(hass, ctrl, {**payload, "slot": 7}, bed_type="silksnow")
    # The report's repeat-add fixture uses mask 0x82. An enabled Mon/Sun alarm sets bit 0.
    assert frames(c) == ["6e0d200501010100071e458390", "6e0d200501010700071e450114"]


async def test_legacy_cancel_low_then_high_and_repeat_query_clock():
    ctrl, c = bed()
    await ctrl.start_notify()
    ctrl.events["clock_available"] = {}
    c.client.write_gatt_char.reset_mock()
    await ctrl.configure_alarm(AlarmRequest(enabled=False, reference_time=datetime.now(UTC)))
    assert frames(c) == ["6e05000073", "6e06000074"]
    repeat, c = bed("nisconup300")
    await repeat.start_notify()
    repeat.events["clock_available"] = {}
    c.client.write_gatt_char.reset_mock()
    await repeat.refresh_alarms()
    with patch(
        "custom_components.adjustable_bed.beds.casper_base.silksnow.dt_util.now",
        return_value=datetime(2026, 11, 27, 8, 30, 15, tzinfo=UTC),
    ):
        await repeat.sync_clock()
    assert frames(c) == ["6e0820050100009c", "6e0d20080301380b1b081e0f3a"]


def test_parser_keeps_only_direct_bed_events_and_raw_motor_identity():
    for vector in FROZEN["vectors"]:
        if vector["action"] == "parse":
            assert decode(bytes.fromhex(vector["expected_bytes"])) is not None
    assert decode(bytes.fromhex("6e16010186")).name == "music_available"
    parser = Receive()
    packet = bytes.fromhex("6e200b040102001234563c")
    assert not parser.feed(packet[:4])
    assert parser.feed(packet[4:]) == [packet]
    assert parser.feed(bytes.fromhex("6e9036")) == [bytes.fromhex("6e9036")]
    assert parser.feed(bytes.fromhex("2d00")) == []
    assert decode(bytes.fromhex("6e90362d00")).values == {"index": 1, "status": 2, "angle": 45}
    assert not parser.feed(bytes.fromhex("6e200b040102001234563d"))


async def test_task_cancel_before_text_threshold_dispatches_short_on_original_link():
    ctrl, c = bed("slikenhanced")
    await ctrl.start_notify()
    c.client.write_gatt_char.reset_mock()
    entered = asyncio.Event()
    real_wait = asyncio.wait_for

    async def wait(coro, timeout):
        entered.set()
        return await real_wait(coro, timeout)

    with patch("asyncio.wait_for", side_effect=wait):
        task = asyncio.create_task(ctrl.hold_control("Massage10MinuteTimer", 5000))
        await entered.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert frames(c) == ["6e01005fce"]


async def test_record_settings_reject_a_single_address_child_target():
    ctrl, c = bed("hushl300sh")
    await ctrl.start_notify()
    ctrl.events.update(light_available={}, clock_available={})
    c.client.write_gatt_char.reset_mock()
    with ctrl.side_scope("right"):
        assert ctrl.alarm_capability is None
        with pytest.raises(ServiceValidationError, match="whole receiver"):
            await ctrl.set_light_color((1, 2, 3))
        with pytest.raises(ServiceValidationError, match="whole receiver"):
            await ctrl.configure_alarm(
                AlarmRequest(enabled=False, reference_time=datetime.now(UTC))
            )
    assert not frames(c)


@pytest.mark.parametrize("key", PROFILES)
@pytest.mark.parametrize("transport", [0, 1])
async def test_every_product_action_dispatches_accepted_detail_not_another_product(key, transport):
    ctrl, c = bed(key, transport=transport)
    await ctrl.start_notify()
    details = {row["detail"]: row for row in FROZEN["commands"]}
    accepted = {
        row["action"].removeprefix("deviceFunctionItem"): row
        for group in (1, 2, 3, 5)
        for detail in FROZEN["products"][key][group]
        for row in (details[detail],)
        if row["scope"] == "BED"
    }
    for action, detail in accepted.items():
        c.client.write_gatt_char.reset_mock()
        await ctrl.async_perform_casper_base_action(action)
        movement = action.endswith(("Up", "Down"))
        expected = [detail["opcode"]] * (3 if movement else 1)
        if movement or detail["detail"] in {"8d4551", "8d44d1", "8d5351", "8d52d1"}:
            expected.append(110)
        assert frames(c) == [
            codec.function(opcode, single=transport == 0).hex() for opcode in expected
        ], (key, action)
        if detail["long_opcode"] is not None:
            c.client.write_gatt_char.reset_mock()
            await ctrl.async_perform_casper_base_action(action, save=True)
            assert frames(c) == [codec.function(detail["long_opcode"], single=transport == 0).hex()]


async def test_both_sides_cleanup_does_not_target_the_unattempted_side():
    ctrl, c = bed("hushl300sh")
    await ctrl.start_notify()
    c.client.write_gatt_char.reset_mock()
    c.client.write_gatt_char.side_effect = lambda *args, **kwargs: c.cancel_command.set()
    with ctrl.side_scope("both"):
        await ctrl.move_back_up()
    assert frames(c) == ["6e01002493", "6e01006edd"]


@pytest.mark.parametrize("transport", [0, 1])
async def test_music_page_follows_the_bed_music_reply(transport, monkeypatch):
    from custom_components.adjustable_bed.beds.casper_base import controller as casper

    monkeypatch.setattr(casper, "MUSIC_PAGE_WAIT_S", 0.01)
    single = transport == 0
    ctrl, c = bed("nisconxc455b", transport=transport)
    native_runtime(ctrl, c)
    await ctrl.start_notify()
    # The app's product menu asks for music after the clock and light.
    assert frames(c)[3] == ("01" if single else "6e15010185")
    page = {
        spec.key.removeprefix("casper_music_page_"): spec
        for spec in ctrl.controller_button_specs
        if spec.key.startswith("casper_music_page_")
    }
    # The page's Bluetooth switch is the Bluetooth music switch.
    assert set(page) == {
        "musicnextsong", "musicpauseplay", "musicprevioussong",
        "musicshakemode", "musicswitchsoundtrack", "musicvolumudown", "musicvolumuup",
    }
    assert not any(ctrl.controller_button_available(spec.key) for spec in page.values())
    with pytest.raises(ValueError):
        await page["musicnextsong"].press_fn(ctrl)
    receive = c.client.start_notify.call_args.args[1]
    receive(None, bytearray.fromhex("6e16010186"))
    assert all(ctrl.controller_button_available(spec.key) for spec in page.values())

    async def press(key):
        c.client.write_gatt_char.reset_mock()
        await page[key].press_fn(ctrl)
        return frames(c)

    def sent(*codes):
        return [codec.function(code, single=single).hex() for code in codes]

    assert await press("musicnextsong") == sent(0xD3)
    assert await press("musicvolumuup") == sent(0xD4)
    # With Bluetooth audio off, switching the sound track turns it on first, as the page does.
    assert await press("musicswitchsoundtrack") == sent(0xD8, 0xC4)
    assert c.controller_state[CASPER_BASE_MUSIC_BLUETOOTH] is True


def test_products_without_the_music_flag_have_no_music_page():
    ctrl, _ = bed("slikpremier")
    assert not any(spec.key.startswith("casper_music_page_") for spec in ctrl.controller_button_specs)


async def test_music_page_survives_a_reconnect_and_waits_for_its_reply(monkeypatch):
    from custom_components.adjustable_bed.beds.casper_base import controller as casper

    monkeypatch.setattr(casper, "MUSIC_PAGE_WAIT_S", 0.05)
    ctrl, c = bed("nisconxc455b")
    native_runtime(ctrl, c)
    await ctrl.start_notify()
    c.client.start_notify.call_args.args[1](None, bytearray.fromhex("6e16010186"))
    key = "casper_music_page_musicnextsong"
    spec = next(spec for spec in ctrl.controller_button_specs if spec.key == key)
    # An idle disconnect keeps the page a bed has already confirmed, also in
    # the controller the next connection builds.
    ctrl.on_disconnect()
    assert ctrl.controller_button_available(key)
    c.capability_controller = ctrl
    ctrl._music_bluetooth = True
    replacement = SilkSnowController(c, product="nisconxc455b")
    assert replacement.controller_button_available(key)
    # Bluetooth audio the bed last had stays on until it reports otherwise.
    assert replacement._music_bluetooth
    ctrl._music_bluetooth = False
    assert not SilkSnowController(c, product="nisconup355b").controller_button_available(
        "casper_music_page_musicnextsong"
    )
    await ctrl.start_notify()
    c.client.write_gatt_char.reset_mock()
    press = asyncio.create_task(spec.press_fn(ctrl))
    for _ in range(3):
        await asyncio.sleep(0)
    assert not frames(c)
    c.client.start_notify.call_args.args[1](None, bytearray.fromhex("6e16010186"))
    await press
    assert frames(c) == [codec.function(0xD3).hex()]
    # Without a reply on this connection, the press is refused after a short wait.
    ctrl.on_disconnect()
    await ctrl.start_notify()
    c.client.write_gatt_char.reset_mock()
    with pytest.raises(ValueError):
        await spec.press_fn(ctrl)
    assert not frames(c)


def bluetooth_switch(ctrl, c):
    from custom_components.adjustable_bed.switch import AdjustableBedControllerSwitch

    spec = next(s for s in ctrl.controller_switch_specs if s.key == "casper_music_bluetooth")
    switch = AdjustableBedControllerSwitch(c, spec)
    switch.async_write_ha_state = MagicMock()
    return spec, switch


@pytest.mark.parametrize(
    ("controller", "model"),
    [
        (SilkSnowController, "nisconxc455b"),
        (CasperBaseController, "nisconup355b"),
        (HushBaseController, "thrivesleeplevel5"),
    ],
)
async def test_bluetooth_music_is_one_switch_the_bed_reports(controller, model, monkeypatch):
    from custom_components.adjustable_bed.beds.casper_base import controller as casper

    monkeypatch.setattr(casper, "MUSIC_PAGE_WAIT_S", 0.01)
    _, c = make()
    ctrl = controller(c, product=model)
    c.controller = ctrl
    native_runtime(ctrl, c)
    await ctrl.start_notify()
    receive = c.client.start_notify.call_args.args[1]
    spec, switch = bluetooth_switch(ctrl, c)
    assert spec.card == CARD_AUDIO and spec.translation_key == "casper_music_bluetooth"
    assert not spec.entity_registry_enabled_default and not spec.cancel_running
    assert not any("musicbluetoothswitch" in b.key for b in ctrl.controller_button_specs)
    c.client.write_gatt_char.reset_mock()
    # D8 toggles, so the switch waits for the music page and the bed's state.
    assert not switch.available
    receive(None, bytearray.fromhex("6e16010186"))
    assert not switch.available and switch.is_on is None
    with raises_key("casper_music_bluetooth_unknown"):
        await switch.async_turn_on()
    receive(None, bytearray.fromhex("6e90b00000"))  # Bluetooth audio off.
    assert switch.available and switch.is_on is False
    await switch.async_turn_off()
    assert frames(c) == []
    await switch.async_turn_on()
    assert frames(c) == ["6e0100d847"]
    assert switch.is_on is True
    await switch.async_turn_on()
    assert frames(c) == ["6e0100d847"]
    # The bed's next report wins.
    receive(None, bytearray(codec.record_20_len(9, 3, 2, (0, 0))))
    assert switch.is_on is False


def test_a_pairs_parent_switches_bluetooth_music_on_both_sides():
    # The paired parent combines a switch both receivers offer as the same spec.
    left, _ = bed("nisconup355b")
    right, _ = bed("nisconup355b")
    (spec,) = left.controller_switch_specs
    assert spec.combine_sides and spec in right.controller_switch_specs


def test_products_without_the_music_page_keep_the_listed_bluetooth_key():
    ctrl, _ = bed("nisconxc303")
    assert not ctrl.controller_switch_specs
    assert "casper_musicbluetoothswitch" in {b.key for b in ctrl.controller_button_specs}


@pytest.mark.parametrize("controller", [SilkSnowController, CasperBaseController, HushBaseController])
async def test_a_bluetooth_report_before_the_write_makes_the_toggle_unneeded(controller):
    _, c = make()
    ctrl = controller(c, product="nisconup355b")
    c.controller = ctrl
    native_runtime(ctrl, c)
    await ctrl.start_notify()
    receive = c.client.start_notify.call_args.args[1]
    receive(None, bytearray.fromhex("6e16010186"))
    receive(None, bytearray.fromhex("6e90b00000"))  # Bluetooth audio off.
    spec, _ = bluetooth_switch(ctrl, c)
    c.client.write_gatt_char.reset_mock()
    async with ctrl._ble_lock:
        task = asyncio.create_task(spec.set_fn(ctrl, True))
        for _ in range(5):
            await asyncio.sleep(0)
        receive(None, bytearray.fromhex("6e90b02000"))  # On, before D8 is submitted.
    await task
    # D8 would have turned it off again.
    assert frames(c) == []
    assert c.controller_state[CASPER_BASE_MUSIC_BLUETOOTH] is True


async def test_music_bluetooth_changes_only_when_its_frame_went_out():
    ctrl, c = bed("nisconxc455b")
    native_runtime(ctrl, c)
    await ctrl.start_notify()
    receive = c.client.start_notify.call_args.args[1]
    receive(None, bytearray.fromhex("6e16010186"))
    receive(None, bytearray.fromhex("6e90b00000"))
    spec, _ = bluetooth_switch(ctrl, c)
    c.client.write_gatt_char.side_effect = asyncio.CancelledError
    with pytest.raises(asyncio.CancelledError):
        await spec.set_fn(ctrl, True)
    assert c.controller_state[CASPER_BASE_MUSIC_BLUETOOTH] is False
    c.client.write_gatt_char.side_effect = None
    await spec.set_fn(ctrl, True)
    assert c.controller_state[CASPER_BASE_MUSIC_BLUETOOTH] is True


async def test_a_bluetooth_report_during_the_switch_write_wins():
    ctrl, c = bed("nisconxc455b")
    native_runtime(ctrl, c)
    await ctrl.start_notify()
    receive = c.client.start_notify.call_args.args[1]
    receive(None, bytearray.fromhex("6e16010186"))
    receive(None, bytearray.fromhex("6e90b00000"))
    spec, _ = bluetooth_switch(ctrl, c)

    async def write(*_args, **_kwargs):
        # The bed reports Bluetooth audio still off while the switch is pending.
        receive(None, bytearray.fromhex("6e90b00000"))

    c.client.write_gatt_char.side_effect = write
    await spec.set_fn(ctrl, True)
    assert c.controller_state[CASPER_BASE_MUSIC_BLUETOOTH] is False
