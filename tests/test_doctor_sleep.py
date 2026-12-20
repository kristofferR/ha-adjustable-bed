"""DoctorSleep selection, receiver replies and live user actions."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.const import CONF_ADDRESS
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.alarm import AlarmRequest
from custom_components.adjustable_bed.beds.richmat_mh import protocol as wire
from custom_components.adjustable_bed.beds.richmat_mh.app_catalog import catalog
from custom_components.adjustable_bed.beds.richmat_mh.controller import (
    ALARM_STATUS_KEY,
    ANGLE_KEYS,
    INTENSITY_KEYS,
    WAIST_MODE_KEY,
    resolve_model,
)
from custom_components.adjustable_bed.beds.richmat_mh.doctor_sleep import (
    DoctorSleepController,
    calendar_clock,
)
from custom_components.adjustable_bed.command_scheduler import CommandIntent, DeviceCommandScheduler
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.discovery_hints import first_pass
from custom_components.adjustable_bed.profile_id import profile_route, resolve_profile_id
from custom_components.adjustable_bed.profiles import doctor_sleep as app
from custom_components.adjustable_bed.profiles.richmat_mh_apps import variants
from custom_components.adjustable_bed.switch import AdjustableBedControllerSwitch
from tests.doctor_sleep_vectors import WRITES
from tests.error_helpers import raises_key
from tests.hold_lease_wire import virtual_clock
from tests.test_bedtech_classic import frames, make
from tests.test_bluetooth_matchers import _info
from tests.test_controller_contract import _FactoryCoordinator
from tests.test_richmat_family_flow import answer, setup_flow
from tests.test_richmat_mh import _char, _service
from tests.test_richmat_mh import sleeps as sleeps
from tests.test_richmat_vectors import _decode

_NOW = datetime(2026, 12, 20, 6, 30, tzinfo=UTC)
_ALARM = AlarmRequest(enabled=True, hour=7, minute=30, wake_action="memory_1", reference_time=_NOW)


def receiver(model: str) -> DoctorSleepController:
    return make(model, receiver=DoctorSleepController)


def notify(ctrl: DoctorSleepController, *frames: str) -> None:
    for frame in frames:
        ctrl._handle_notification(None, bytearray.fromhex(frame))


def callback(model: str) -> DoctorSleepController:
    ctrl = receiver(model)
    ctrl._classifier.rx_type = "INIT"
    notify(ctrl, "6e900001ff", "6e09010179")
    return ctrl


def test_all_frozen_writes_and_both_clock_encodings():
    assert len(WRITES) == 501
    assert [_decode(bytes.fromhex(frame)).hex() for frame in WRITES] == list(WRITES)
    for timestamp, zone, expected in (
        (1700000000, 1, "6e200c0802016553f100014f"),
        (1750000000, -5, "6e200c080201684ee180fffffffbb4"),
    ):
        now = datetime.fromtimestamp(timestamp, timezone(timedelta(hours=zone)))
        assert calendar_clock(now)[0].hex() == expected


def test_name_and_selection_cover_the_whole_picker():
    choices = variants(app.APP)
    assert len(app.SURFACES) == 467
    assert len(app.UNNUMBERED) == 47
    for key in app.SURFACES:
        assert resolve_model(app.APP, f"model_{key}", None) == (key, None)
        assert f"model_{key}" in choices
        if len(key) == 4:
            name = key[:2].upper() + key[2:] + "1234"
            assert first_pass(_info(name=name.upper())).name(app.APP)
            expected = f"{key}_plain" if key in app.UNNUMBERED else key
            assert resolve_model(app.APP, "auto", name) == (expected, None)
        else:
            assert resolve_model(app.APP, "auto", key)[1] == "no_name"
    for name in ("qRrM007", "Cool Touch Bed"):
        assert resolve_model(app.APP, "auto", name)[1] == "choose_model"
    for variant in ("sleep", "model_qrrm", "model_cfrm_mattress"):
        assert variant not in choices
        assert resolve_model(app.APP, variant, None)[1] == "unknown_model"
    assert not first_pass(_info(name="HJ_Bed")).name(app.APP)


async def test_prompted_receiver_restores_the_short_model_in_the_factory(hass):
    flow = setup_flow(hass, name="QRRM0001")
    form, finish = await answer(flow, app.APP)
    assert form["step_id"] == "profile_questions"
    finish.assert_not_awaited()
    with patch.object(flow, "_finish_with_verify", new=AsyncMock()) as finish:
        await flow.async_step_profile_questions({const.CONF_PROTOCOL_VARIANT: "model_3i"})
    data = finish.call_args.args[0]
    assert data[const.CONF_BED_TYPE] == app.APP
    data[CONF_ADDRESS] = "11:22:33:44:55:66"
    data[const.CONF_PROFILE_ID] = resolve_profile_id(data)
    route = profile_route(data[const.CONF_PROFILE_ID])
    entry = MockConfigEntry(domain=const.DOMAIN, source="import", version=5, data=data)
    entry.add_to_hass(hass)
    coordinator = _FactoryCoordinator()
    coordinator.hass, coordinator.entry = hass, entry
    ctrl = await create_controller(coordinator, route.bed_type, route.variant, None)
    assert isinstance(ctrl, DoctorSleepController)
    assert ctrl.model.model_id == "3i"
    assert not ctrl.supports_single_address_pairing


@pytest.mark.parametrize("service,tx,rx", wire.GATT_MAPS)
async def test_transport_resolves_live_characteristics_and_subscribes_both(service, tx, rx):
    ctrl = receiver("garm")
    writer = _char(tx, "write", "indicate")
    reader = _char(rx, "notify")
    ctrl.client.services = [_service(service, writer, reader)]
    await ctrl.async_discover_capabilities()
    assert ctrl._write_char is writer
    assert ctrl._notify_chars == [reader, writer]


def test_named_holders_and_visible_siblings():
    def codes(model):
        return {c.code for c in catalog(app.APP)[model].controls if c.route == "L"}

    for key in ("b8tt", "b9tt", "wurm", "larm_plain"):
        assert {0x4D, 0x4F} <= codes(key)
        assert 0x4E not in codes(key)
    assert 0x4E in codes("larm")
    for key in ("b1rm", "r2rm"):
        assert 0xAF in codes(key)
    assert not {0x3B, 0xA4, 0xA5, 0x5A, 0x4B, 0xD9} & {
        c.code for m in catalog(app.APP).values() for c in m.controls
    }


def test_version_alone_does_not_select_a_callback_and_each_init_replaces_the_page():
    ctrl = receiver("7irm")
    ctrl._classifier.rx_type = "INIT"
    notify(ctrl, "6e900001ff")
    assert ctrl.route == "L"
    notify(ctrl, "6e0901", "0179")
    assert ctrl.route == "C" and ctrl.alarm_capability.slots == 3
    assert ctrl._light_page() is None
    notify(ctrl, "6e0e00037f")
    assert ctrl.alarm_capability is None and ctrl._light_page() == "led"
    notify(ctrl, "6e22000090")
    assert ctrl._light_page() is None
    notify(ctrl, "6e903c7f00", "6e90a02a00")
    state = ctrl._coordinator.controller_state
    assert state[ANGLE_KEYS["pillow"]] == 25
    assert [state[INTENSITY_KEYS[z]] for z in ("head", "foot")] == [2, 5]
    ctrl.on_disconnect()
    assert ctrl.route == "C" and ctrl._angles()


async def test_cached_capabilities_admit_reconnect_but_cannot_authorize_a_write(sleeps):
    ctrl = receiver("garm")
    ctrl._classifier.rx_type = "INIT"
    notify(ctrl, "6e09010078", "6e0e00037f")
    ctrl.on_disconnect()
    assert ctrl._alarm_page() and ctrl._light_page()
    ctrl.validate_alarm(replace(_ALARM, slot_provided=False))
    with raises_key("bed_changed"):
        await ctrl.configure_alarm(replace(_ALARM, slot_provided=False))
    assert not frames(ctrl)
    ctrl._owner_client = ctrl.client
    await ctrl._run_session_setup()
    assert not (ctrl._alarm_page() or ctrl._light_page())


async def test_no_memory_overwrite_through_an_ordinary_press(sleeps):
    ctrl = callback("3i")
    with raises_key("button_confirmation_required"):
        await ctrl.tap(0xB3)
    with raises_key("button_confirmation_required"):
        await ctrl.program_memory(3)
    reset = next(b for b in ctrl.controller_button_specs if b.key == "richmat_mh_62")
    assert reset.enforce_confirmation and reset.hold is None
    with raises_key("button_confirmation_required"):
        await reset.press_fn(ctrl)
    assert not frames(ctrl)
    await ctrl.program_memory_confirmed(3)
    assert frames(ctrl) == ["6e0100b322", "6e01006edd"]
    assert reset.confirmed_press_fn is not None
    await reset.confirmed_press_fn(ctrl)
    assert frames(ctrl)[-2:] == ["6e010062d1", "6e01006edd"]


async def test_confirmation_cannot_move_from_callback_slot_three_to_legacy_slot_four(sleeps):
    ctrl = callback("3i")
    save = next(b for b in ctrl.controller_button_specs if b.key == "program_memory_3")
    assert save.confirmed_press_fn is not None
    legacy = receiver("3i")
    assert legacy._memory_slots()[4][1].code == 0xB3
    with raises_key("bed_changed"):
        await save.confirmed_press_fn(legacy)
    assert not frames(legacy)
    await save.confirmed_press_fn(ctrl)
    assert frames(ctrl) == ["6e0100b322", "6e01006edd"]


async def test_callback_memory_and_alarm_choices_on_every_receiver(sleeps):
    for key, model in catalog(app.APP).items():
        ctrl = receiver(key)
        ctrl._classifier.rx_type = "INIT"
        notify(ctrl, "6e09010078")
        assert {ctrl._alarm_option_codes[name] for name in ctrl.richmat_mh_alarm_positions} == set(
            model.features.alarm
        )
        for name in ctrl.alarm_capability.wake_actions if ctrl.alarm_capability else ():
            if name == "none":
                continue
            request = replace(_ALARM, wake_action=name, slot_provided=False)
            with patch("homeassistant.util.dt.now", return_value=_NOW):
                await ctrl.configure_alarm(request)
            assert (
                frames(ctrl)[-1][6:8]
                == f"{ctrl._alarm_option_codes[ctrl._alarm_positions[name]]:02x}"
            )
        if not model.features.call:
            continue
        ctrl = callback(key)
        assert ctrl.alarm_capability is not None
        if key.removesuffix("_plain") in ("7irm", "amrn"):
            assert ctrl.alarm_capability.slots == 3
            for slot, code in enumerate(("2e", "2f", "30"), 1):
                await ctrl.configure_alarm(replace(_ALARM, slot=slot, wake_action="none"))
                assert frames(ctrl)[-2][6:8] == f"{slot:02x}"
                assert frames(ctrl)[-1][6:8] == code
        else:
            assert {ctrl._alarm_option_codes[x] for x in ctrl.richmat_mh_alarm_positions} == {
                code for _, code in model.features.alarm_call
            }


async def test_reply_owned_waist_and_ordinary_success_index(sleeps):
    ctrl = receiver("garm")
    ctrl._classifier.rx_type = "INIT"
    notify(ctrl, "6e09010078")
    await ctrl.configure_alarm(replace(_ALARM, slot_provided=False))
    notify(ctrl, "6e07000176")
    assert ctrl._coordinator.controller_state.get(ALARM_STATUS_KEY) != "set"
    ctrl._classifier.rx_type = "ALARM"
    notify(ctrl, "6e07010177")
    assert ctrl._coordinator.controller_state[ALARM_STATUS_KEY] == "set"
    notify(ctrl, "5e1b00010109" + "00" * 24 + "84")
    assert ctrl._coordinator.controller_state[WAIST_MODE_KEY] == "both_decompress"
    selector = next(s for s in ctrl.controller_select_specs if s.key == WAIST_MODE_KEY)
    for name, code in zip(selector.options, (0, 1, 2, 4, 5, 9), strict=True):
        await selector.select_fn(ctrl, name)
        assert frames(ctrl)[-1][6:8] == f"{code:02x}"
    for forbidden in ("left_decompress", "right_decompress", "both_wake", "both_relax"):
        with raises_key("option_unavailable"):
            await ctrl.set_waist_mode(forbidden)
    notify(ctrl, "5e1b" + "00" * 28 + "79")
    assert not ctrl._waist
    with pytest.raises(ValueError):
        await ctrl.set_waist_mode("left_relax")


async def test_calendar_owns_slot_and_refuses_ambiguous_replacements(sleeps):
    ctrl = receiver("kjrm")
    alarm = replace(_ALARM, slot=2, weekdays=(0, 6))
    assert ctrl.alarm_record_identity(alarm) is None
    assert ctrl.alarm_record_identity(
        replace(alarm, slot_provided=False, confirm_slot_overwrite=True)
    ) == (1, -1)
    notify(ctrl, "6e200d0501020201071e2e83")
    bound = replace(alarm, record_identity=ctrl.alarm_record_identity(alarm))
    assert bound.record_identity == (2, 1)
    switch = ctrl.controller_switch_specs[0]
    await switch.set_fn(ctrl, False)
    assert frames(ctrl) == ["6e200d0501010201071e2e827a"]
    notify(ctrl, "6e200d0501030200071e2e83")
    assert ctrl.alarm_record_identity(bound) is None
    with raises_key("bed_changed"):
        await ctrl.configure_alarm(bound)
    assert len(frames(ctrl)) == 1


async def test_refresh_cannot_retarget_a_queued_delete_or_switch(sleeps):
    ctrl = receiver("kjrm")
    ctrl._coordinator.capability_controller = ctrl
    ctrl._coordinator.entity_side = None
    notify(ctrl, "6e200d0501020201071e2e83")
    delete = next(b for b in ctrl.controller_button_specs if b.key.endswith("_delete_alarm_2"))
    switch = AdjustableBedControllerSwitch(ctrl._coordinator, ctrl.controller_switch_specs[0])
    scheduler = DeviceCommandScheduler("weekly")
    queued = asyncio.Event()

    async def refresh(_context):
        await queued.wait()
        await ctrl.refresh_alarms()
        notify(ctrl, "6e200d0501020200071e2e83")

    async def execute(command, *, cancel_running, resource):
        queued.set()
        await scheduler.execute(
            CommandIntent(lambda _: command(ctrl), cancel_running=cancel_running)
        )

    ctrl._coordinator.async_execute_controller_command = execute
    previous = await scheduler.enqueue(CommandIntent(refresh))
    with raises_key("bed_changed"):
        await switch.async_turn_off()
    await previous.future
    assert delete.confirmed_press_fn is not None
    with raises_key("bed_changed"):
        await delete.confirmed_press_fn(ctrl)
    assert frames(ctrl) == ["6e2008050100009c"]
    await switch.async_turn_off()
    assert frames(ctrl)[-1] == "6e200d0501010200071e2e8279"


async def test_offline_mode_selection_does_not_claim_a_change():
    ctrl = receiver("7irm")
    ctrl.on_disconnect()
    with raises_key("bed_changed"):
        ctrl.set_transmit_mode("2")
    with raises_key("bed_changed"):
        ctrl._select_legacy_command_mode(tuple(ctrl._legacy_command_modes)[2])
    assert ctrl._transmit_mode == 0


async def test_mode_picker_waits_for_notification_setup(sleeps):
    ctrl = receiver("7irm")
    service, tx, rx = wire.GATT_MAPS[0]
    ctrl.client.services = [_service(service, _char(tx, "write"), _char(rx, "notify"))]
    await ctrl.async_discover_capabilities()
    subscribing, release = asyncio.Event(), asyncio.Event()

    async def subscribe(*_args):
        subscribing.set()
        await release.wait()

    ctrl.client.start_notify = subscribe
    task = asyncio.create_task(ctrl.start_notify())
    await subscribing.wait()
    option = tuple(ctrl._legacy_command_modes)[2]
    try:
        with raises_key("option_unavailable"):
            ctrl.set_transmit_mode("2")
        with raises_key("option_unavailable"):
            ctrl._select_legacy_command_mode(option)
    finally:
        release.set()
        await task
    ctrl._select_legacy_command_mode(option)
    assert ctrl._transmit_mode == 2


async def test_mode_is_pinned_until_end_and_a_replacement_link_receives_nothing():
    with virtual_clock():
        ctrl = receiver("7irm")
        await ctrl._run_session_setup()
        ctrl.client.write_gatt_char.reset_mock()
        ctrl.set_transmit_mode("1")

        async def change_mode(*args, **kwargs):
            ctrl.set_transmit_mode("2")

        ctrl.client.write_gatt_char.side_effect = change_mode
        await ctrl.hold_control("mh_24", 150)
        assert frames(ctrl) == ["6e01012494", "6e01012494", "6e01016ede"]
        old = ctrl.client

        async def reconnect(*args, **kwargs):
            ctrl._session_generation += 1
            ctrl._coordinator.client = MagicMock(is_connected=True)

        old.write_gatt_char.side_effect = reconnect
        with raises_key("bed_changed"):
            await ctrl.hold_control("mh_24", 150)
        ctrl.client.write_gatt_char.assert_not_called()


async def test_delayed_target_dies_with_the_entry(sleeps):
    ctrl = callback("7irm")
    task = asyncio.create_task(ctrl.set_angle(0, 20))
    await asyncio.sleep(0)
    ctrl._coordinator.entry.data["protocol_variant"] = "model_cfrm"
    with raises_key("bed_changed"):
        await task
    assert not frames(ctrl)
