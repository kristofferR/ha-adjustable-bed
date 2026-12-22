"""+XP BASE model selection, owned writes and acknowledged settings."""

import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.config_entries import SOURCE_BLUETOOTH
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import _async_sync_profile_ids, const, services
from custom_components.adjustable_bed.alarm import AlarmRequest
from custom_components.adjustable_bed.beds.dreamsense.nordic_ergo import (
    ALARM_CONFIRMATION,
    ALARM_SETTING,
)
from custom_components.adjustable_bed.beds.dreamsense.xpbase import (
    STRIP_COLOR,
    XPBaseController,
    XPReceive,
)
from custom_components.adjustable_bed.button import _button_entities_for
from custom_components.adjustable_bed.codec import richmat as codec
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.discovery_hints._hints import Advertisement
from custom_components.adjustable_bed.discovery_hints.xpbase import HINTS
from custom_components.adjustable_bed.profiles import xpbase
from custom_components.adjustable_bed.state_keys import LIGHT_TIMER_OPTION
from tests.error_helpers import raises_key
from tests.form_helpers import finish_new_bed, form_answers, options_of
from tests.test_atlas_lift import packet_info
from tests.test_config_flow import _advance_only_progress, _patch_gate
from tests.test_dreamsense import make_client, written
from tests.test_richmat_family_flow import setup_flow
from tests.xpbase_vectors import KEYS

NOW = datetime(2024, 1, 1, 1, tzinfo=timezone(timedelta(hours=1)))
ROOT = "custom_components.adjustable_bed.beds.dreamsense."


async def runtime(hass, model, client):
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        data={
            CONF_ADDRESS: "11:22:33:44:55:68",
            CONF_NAME: "+XP BASE",
            const.CONF_BED_TYPE: const.BED_TYPE_XPBASE,
            const.CONF_PROTOCOL_VARIANT: model,
            const.CONF_HAS_MASSAGE: True,
            const.CONF_DISABLE_ANGLE_SENSING: True,
        },
    )
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    coordinator._client = client
    controller = await create_controller(coordinator, const.BED_TYPE_XPBASE, model, client)
    assert isinstance(controller, XPBaseController)
    coordinator._controller = controller
    controller._wait = AsyncMock()
    with patch("homeassistant.util.dt.now", return_value=NOW):
        await controller.start_notify()
    return coordinator, controller


def test_only_packet_name_with_case_sensitive_keyword_suggests_app():
    (hint,) = HINTS
    assert hint.matches(Advertisement("", frozenset(), {}, "My FNRM bed"))
    assert hint.matches(Advertisement("", frozenset(), {}, "L&P 1"))
    assert not hint.matches(Advertisement("FMRM", frozenset(), {}, "fnrm"))
    assert not hint.matches(Advertisement("FMRM", frozenset(), {}, "L&P"))


@pytest.mark.parametrize("model", ["FMRM", "FNRM"])
async def test_setup_preserves_product_and_offline_controls(hass, model):
    flow = setup_flow(hass, **{const.CONF_BED_TYPE: const.BED_TYPE_XPBASE})
    flow._discovery_info = None
    with patch.object(flow, "_verification_possible", return_value=False):
        result = await flow.async_step_profile_questions({const.CONF_PROTOCOL_VARIANT: model})
        result = await finish_new_bed(flow, result)
    saved = MockConfigEntry(domain=const.DOMAIN, data=result["data"])
    saved.add_to_hass(hass)
    _async_sync_profile_ids(hass, saved)
    assert saved.data[const.CONF_PROFILE_ID] == f"xpbase:{model}"
    assert saved.data[const.CONF_HAS_MASSAGE]
    coordinator = AdjustableBedCoordinator(hass, saved)
    await coordinator.async_prime_offline_controller()
    assert coordinator.capability_controller.profile == xpbase.PROFILES[model]


@pytest.mark.parametrize("valid_tx", [False, True])
async def test_live_setup_needs_write_but_not_notify(hass, enable_custom_integrations, valid_tx):
    manager = hass.config_entries.flow
    choice = await manager.async_init(
        const.DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=packet_info("Receiver", "xFMRM123")
    )
    confirm = await manager.async_configure(
        choice["flow_id"], {"bed_type_choice": const.BED_TYPE_XPBASE}
    )
    product = await manager.async_configure(
        confirm["flow_id"], {const.CONF_BED_TYPE: const.BED_TYPE_XPBASE}
    )
    assert product["step_id"] == "profile_questions"
    settings = await manager.async_configure(
        product["flow_id"], {const.CONF_PROTOCOL_VARIANT: "FNRM"}
    )
    client = make_client(1)
    client.services[0].characteristics.pop()
    if not valid_tx:
        client.services[0].characteristics[0].properties = ["write-without-response"]
    client.disconnect = AsyncMock()
    with (
        patch.object(AdjustableBedConfigFlow, "_verification_possible", return_value=True),
        _patch_gate("hci0", -53),
        patch("bleak_retry_connector.establish_connection", AsyncMock(return_value=client)),
    ):
        progress = await manager.async_configure(settings["flow_id"], form_answers(settings))
        report = await _advance_only_progress(hass, progress)
    assert report["step_id"] == "verify_connection", report
    client.write_gatt_char.assert_not_awaited()
    client.disconnect.assert_awaited_once()
    if valid_tx:
        assert (
            "The app's connection type is available"
            in report["description_placeholders"]["capabilities"]
        )
    else:
        assert options_of(report["data_schema"].schema["action"]) == ["retry", "change_app"]


@pytest.mark.parametrize("layout", range(6))
@pytest.mark.parametrize("model", ["FMRM", "FNRM"])
async def test_session_and_button_gates(hass, model, layout):
    client = make_client(layout, without_response=layout % 2 == 0)
    coordinator, controller = await runtime(hass, model, client)
    route = int(bool(layout))
    assert written(coordinator) == [
        KEYS["ExitLimit"][route],
        *(["6e200c08020165920080011d", "6e200d080301360101010000e0"] if model == "FNRM" else []),
        KEYS["CheckClock"][route],
        KEYS["CheckLight"][route],
    ]
    assert all(
        call.args[0] is client.services[0].characteristics[0]
        and call.kwargs["response"] is (layout % 2 != 0)
        for call in client.write_gatt_char.await_args_list
    )
    assert bool(controller.alarm_capability) == (model == "FNRM")
    assert not controller.supports_light_timer
    entities = _button_entities_for(hass, coordinator)
    client.write_gatt_char.reset_mock()
    for key in (
        "ControlBoxLock",
        "xpbase_lock_long",
        "save_MemoryPosition1",
        "save_AntiSnoring",
        "save_ZeroGravity",
    ):
        entity = next(e for e in entities if e.unique_id.endswith("_" + key))
        with raises_key("button_confirmation_required"):
            await entity.async_press()
    assert not written(coordinator)


async def test_mixed_gatt_uses_independent_endpoints_and_last_format(hass):
    client = make_client(2)
    tx, rx = client.services[0].characteristics
    rx.properties = ["indicate"]
    client.services.extend(make_client(0).services)
    coordinator, controller = await runtime(hass, "FNRM", client)
    assert client.start_notify.await_args.args[0] is client.services[1].characteristics[1]
    assert client.write_gatt_char.await_args.args[0] is tx
    assert written(coordinator)[0] == "00"
    with raises_key("dreamsense_side"):
        controller.select_side("right")


@pytest.mark.parametrize("replace_link", [False, True])
async def test_audio_release_stays_on_original_link_and_side(hass, replace_link):
    client = make_client(1)
    coordinator, controller = await runtime(hass, "FNRM", client)
    client.write_gatt_char.reset_mock()
    controller.select_side("right")
    replacement = make_client(1)

    async def during_write(_char, data, **kwargs):
        if data == bytes.fromhex("6e0101c434"):
            controller.select_side("left")
            coordinator.cancel_command.set()
            if replace_link:
                coordinator._client = replacement

    client.write_gatt_char.side_effect = during_write
    entity = next(
        e
        for e in _button_entities_for(hass, coordinator)
        if e.unique_id.endswith("_MusicSwitchSoundTrack")
    )
    await entity.async_press()
    assert [c.args[1].hex() for c in client.write_gatt_char.await_args_list] == [
        "6e0101c434",
        *([] if replace_link else ["6e01016ede"]),
    ]
    replacement.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("model,default", [("FMRM", "15 min"), ("FNRM", "5 min")])
async def test_white_and_color_share_one_leading_edge_and_duration_caches_local_color(
    hass, model, default, freezer
):
    from custom_components.adjustable_bed.select import _select_entities_for

    client = make_client()
    coordinator, controller = await runtime(hass, model, client)
    client.write_gatt_char.reset_mock()
    controller._wait.reset_mock()
    notify, callback = client.start_notify.await_args.args
    callback(notify, bytearray.fromhex("6e0e00037f"))
    assert coordinator.controller_state[LIGHT_TIMER_OPTION] == default
    white = next(
        e for e in _button_entities_for(hass, coordinator) if e.unique_id.endswith("_xpbase_white")
    )
    timer = next(
        e for e in _select_entities_for(hass, coordinator) if e.unique_id.endswith("_light_timer")
    )
    assert timer.options == ["Always on", *[f"{i} min" for i in range(1, 16)]]
    await services.async_register_services(hass)
    with (
        patch.object(
            services, "_resolve_sided_targets", return_value=([(coordinator, const.SIDE_BOTH)], [])
        ),
    ):
        started = asyncio.Event()
        release = asyncio.Event()

        async def slow_write(*args, **kwargs):
            started.set()
            await release.wait()

        client.write_gatt_char.side_effect = slow_write
        first = asyncio.create_task(white.async_press())
        await started.wait()
        freezer.tick(timedelta(milliseconds=50))
        second = asyncio.create_task(
            hass.services.async_call(
                const.DOMAIN,
                "dreamsense_light",
                {"device_id": "bed", "rgb_color": [18, 52, 86]},
                blocking=True,
            )
        )
        try:
            for _ in range(30):
                if coordinator.command_scheduler.diagnostics["queue_depth"]:
                    break
                await asyncio.sleep(0)
            assert coordinator.command_scheduler.diagnostics["queue_depth"] == 1
            freezer.tick(timedelta(milliseconds=100))
        finally:
            release.set()
            await asyncio.gather(first, second)
        assert controller.persisted_app_state["color"] == [255, 255, 255]
        await timer.async_select_option("Always on")
        assert coordinator.controller_state[STRIP_COLOR] == "#123456"
        assert controller.persisted_app_state["seconds"] == 0
        await hass.services.async_call(
            const.DOMAIN,
            "dreamsense_light",
            {"device_id": "bed", "rgb_color": [0, 0, 0], "seconds": 900},
            blocking=True,
        )
        with raises_key("whole_number_required"):
            await hass.services.async_call(
                const.DOMAIN,
                "dreamsense_light",
                {"device_id": "bed", "seconds": 0.5},
                blocking=True,
            )
        with raises_key("dreamsense_action"):
            await hass.services.async_call(
                const.DOMAIN, "dreamsense_light", {"device_id": "bed", "seconds": 61}, blocking=True
            )
    assert written(coordinator) == [
        "6e0cffff786e0dffff79",
        "6e0bffff77",
        "6e0cff00796e0d00007b",
        "6e0b038400",
    ]
    assert [call.args[0] for call in controller._wait.await_args_list] == [200, 200]
    saved = controller.persisted_app_state
    controller.on_disconnect()
    assert coordinator.controller_state[STRIP_COLOR] == "#000000"
    await controller.start_notify()
    client.write_gatt_char.reset_mock()
    controller.restore_persisted_app_state(saved)
    with patch(ROOT + "nordic_ergo.REPLY_TIMEOUT_S", 0), raises_key("dreamsense_capability"):
        await timer.async_select_option("1 min")
    callback(notify, bytearray.fromhex("6e0e00037f"))
    assert not controller._gate("light")
    notify, callback = client.start_notify.await_args.args

    async def late_reply():
        assert not written(coordinator)
        callback(notify, bytearray.fromhex("6e0e00037f"))
        assert coordinator.controller_state[STRIP_COLOR] == "#000000"
        assert coordinator.controller_state[LIGHT_TIMER_OPTION] == "15 min"

    with patch.object(controller._alarm_event, "wait", side_effect=late_reply):
        await timer.async_select_option("1 min")
    assert written(coordinator) == ["6e0b003cb5"]


@pytest.mark.parametrize("layout", [0, 1])
@pytest.mark.parametrize(
    "mode,high",
    [("memory_1", "6e06012ea3"), ("anti_snore", "6e060146bb"), ("zero_g", "6e060145ba")],
)
async def test_single_alarm_uses_fresh_time_and_only_persists_acknowledged_selection(
    hass, layout, mode, high
):
    client = make_client(layout)
    coordinator, controller = await runtime(hass, "FNRM", client)
    client.write_gatt_char.reset_mock()
    notify, callback = client.start_notify.await_args.args
    callback(notify, bytearray.fromhex("6e09010078"))
    stale = {"selected_at": "2023-12-30T08:00:00+01:00", "wake_action": mode}
    controller.restore_persisted_app_state({"alarm": stale})
    assert coordinator.controller_state[ALARM_SETTING]["selected_at"] == stale["selected_at"]
    assert not written(coordinator)

    async def reply(_char, data, **kwargs):
        if data == bytes.fromhex(high):
            callback(notify, bytearray.fromhex("6e07010177"))
        if data == bytes.fromhex("6e06000074"):
            callback(notify, bytearray.fromhex("6e07010278"))

    client.write_gatt_char.side_effect = reply
    await services.async_register_services(hass)
    with (
        patch("homeassistant.util.dt.now", return_value=NOW),
        patch.object(
            services, "_resolve_sided_targets", return_value=([(coordinator, const.SIDE_BOTH)], [])
        ),
    ):
        await hass.services.async_call(
            const.DOMAIN,
            "set_alarm",
            {
                "device_id": "bed",
                "enabled": True,
                "time": "06:00:00",
                "wake_action": mode,
                "confirm_custom_position": True,
            },
            blocking=True,
        )
        assert coordinator.controller_state[ALARM_CONFIRMATION] == "saved"
        assert controller.persisted_app_state["alarm"] == {
            "selected_at": "2024-01-01T06:00:00+01:00",
            "time": "06:00",
            "wake_action": mode,
        }
        await hass.services.async_call(
            const.DOMAIN, "set_alarm", {"device_id": "bed", "enabled": False}, blocking=True
        )
    assert controller.persisted_app_state["alarm"] is None
    assert written(coordinator) == ["6e052c009f", high, "6e05000073", "6e06000074"]


async def test_no_stale_or_ambiguous_alarm_replay(hass):
    client = make_client()
    coordinator, controller = await runtime(hass, "FNRM", client)
    client.write_gatt_char.reset_mock()
    notify, callback = client.start_notify.await_args.args
    request = AlarmRequest(enabled=True, hour=1, minute=1, wake_action="zero_g", reference_time=NOW)
    controller.restore_persisted_app_state(
        {"alarm": {"selected_at": NOW.isoformat(), "wake_action": "memory_1"}}
    )
    saved = controller.persisted_app_state["alarm"]

    async def wrong_ack(_char, data, **kwargs):
        callback(notify, bytearray.fromhex("6e07010278"))

    client.write_gatt_char.side_effect = wrong_ack
    with (
        patch(ROOT + "nordic_ergo.REPLY_TIMEOUT_S", 0),
        patch("homeassistant.util.dt.now", return_value=NOW) as now,
    ):
        with raises_key("dreamsense_capability"):
            await controller.configure_alarm(request)
        callback(notify, bytearray.fromhex("6e09010078"))
        now.return_value = NOW + timedelta(minutes=1)
        with raises_key("nordic_ergo_alarm_time"):
            await controller.configure_alarm(request)
        assert not written(coordinator)
        now.return_value = NOW
        for _ in range(2):
            with raises_key("nordic_ergo_alarm_unconfirmed"):
                await controller.configure_alarm(request)
        assert written(coordinator) == ["6e05010074", "6e060045b9"]
        controller.on_disconnect()
        assert controller.persisted_app_state["alarm"] == saved
        assert coordinator.controller_state[ALARM_CONFIRMATION] == "saved"
        assert coordinator.controller_state[ALARM_SETTING] == saved


def test_restored_delays_are_codec_examples_only():
    for minutes, low, high in (
        (-257, "6e05ff0072", "6e06ff45b8"),
        (-1, "6e05ff0072", "6e060045b9"),
        (0, "6e05000073", "6e060045b9"),
        (1440, "6e05a00013", "6e060545be"),
    ):
        assert [b.hex() for b in codec.signed_countdown(minutes, 0x45)] == [low, high]


@pytest.mark.parametrize(
    "chunks,expected",
    [
        (["6e09", "010078"], {"clock"}),
        (["6e0901", "0078"], set()),
        (["6e090100786e2100008f"], set()),
        (["6e090100786e4000", "0a0103020591c8"], set()),
        (["6e20036e0e00037f"], {"light"}),
        (["6e40000700217f6e0e00037f"], {"light"}),
        (["6e0e00037f6e2004926e090100786e"], {"light"}),
        (["6e20070501019c6e07010177"], set()),
        (["6e2009090202012acf6e16010186"], set()),
        (["776e090100786e0e00037f6e09010078"], {"clock", "light"}),
    ],
)
def test_only_usable_menu_signals_survive_the_receive_batch(chunks, expected):
    rx = XPReceive()
    for chunk in chunks:
        rx.feed(bytes.fromhex(chunk))
    assert rx.capabilities == expected
    assert not rx.acknowledgements


@pytest.mark.parametrize("saved,expected", [({}, "#FFFFFF"), ({"color": [18, 52, 86]}, "#123456")])
async def test_duration_first_keeps_initial_or_restored_color_without_sending_it(
    hass, saved, expected
):
    client = make_client(1)
    coordinator, controller = await runtime(hass, "FMRM", client)
    client.write_gatt_char.reset_mock()
    controller.restore_persisted_app_state(saved)
    notify, callback = client.start_notify.await_args.args
    callback(notify, bytearray.fromhex("6e0e00037f"))
    await controller.set_light_timer("1 min")
    assert coordinator.controller_state[STRIP_COLOR] == expected
    assert controller.persisted_app_state["seconds"] == 60
    assert written(coordinator) == ["6e0b003cb5"]


async def test_tx_only_allows_basic_keys_without_feedback_settings(hass):
    client = make_client(1)
    client.services[0].characteristics.pop()
    coordinator, controller = await runtime(hass, "FNRM", client)
    client.start_notify.assert_not_awaited()
    client.write_gatt_char.reset_mock()
    await controller.press("BedLight")
    with raises_key("dreamsense_capability"):
        await controller.configure_alarm(AlarmRequest(enabled=False, reference_time=NOW))
    with raises_key("dreamsense_capability"):
        await controller.set_light_timer("1 min")
    assert written(coordinator) == ["6e01003cab", "6e01006edd"]


async def test_offline_side_selection_uses_latest_preference_owner(hass):
    from custom_components.adjustable_bed.select import _select_entities_for

    client = make_client(1)
    coordinator, first = await runtime(hass, "FNRM", client)
    await coordinator._async_restore_app_state(first)
    first.on_disconnect()
    live = await create_controller(coordinator, const.BED_TYPE_XPBASE, "FNRM", client)
    coordinator._controller = live
    await coordinator._async_restore_app_state(live)
    live._wait = AsyncMock()
    await live.start_notify()
    notify, callback = client.start_notify.await_args.args
    callback(notify, bytearray.fromhex("6e0e00037f"))
    await live.light_settings(color=(18, 52, 86), seconds=60)
    live.on_disconnect()
    coordinator._client = coordinator._controller = None
    selector = next(
        e
        for e in _select_entities_for(hass, coordinator)
        if e.unique_id.endswith("_dreamsense_selected_side")
    )
    await selector.async_select_option("right")
    saved = await coordinator._app_state_store.async_slot("xpbase:FNRM")
    assert saved["color"] == [18, 52, 86] and saved["seconds"] == 60
    assert coordinator.capability_controller is live
    await coordinator._app_state_store.async_save()
