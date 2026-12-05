"""Literal controller vectors from the Thomas Cole Sleep follow-up."""

import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest
from homeassistant.exceptions import ServiceValidationError

from custom_components.adjustable_bed.alarm import AlarmRequest
from custom_components.adjustable_bed.beds.richmat_mh.controller import (
    ANGLE_KEYS,
    INTENSITY_KEYS,
    resolve_model,
)
from custom_components.adjustable_bed.config_flow import _name_rule_setup_name
from custom_components.adjustable_bed.const import BED_TYPE_RICHMAT_THOMAS
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.setup_questions import REQUIRED, _thomas_model_default
from tests.hold_lease_wire import _tool, virtual_clock
from tests.test_richmat_thomas import (
    LEGACY_INIT,
    RELEASE,
    build,
    connect,
    frames,
    notify,
    receiver,
    replies,
)


@pytest.mark.parametrize(
    "name,variant,model,problem",
    [
        ("eArM motor", "auto", "earm", None),
        ("qrrm motor", "auto", None, "choose_model"),
        ("Cool Touch BLE", "auto", None, "choose_model"),
        ("6crm motor", "auto", "6crm", None),
        ("z9z9 motor", "auto", None, "unknown_model"),
        ("qrrm motor", "model_4i_2", "4i_2", None),
    ],
)
def test_model_selection_uses_concrete_prefix_or_explicit_setup(name, variant, model, problem):
    assert resolve_model("thomas", variant, name) == (model, problem)


def test_setup_prefills_concrete_bluetooth_name_only():
    assert _thomas_model_default(_name_rule_setup_name(BED_TYPE_RICHMAT_THOMAS, "7IRM0001")) == "model_7irm"
    assert _thomas_model_default(_name_rule_setup_name(BED_TYPE_RICHMAT_THOMAS, "QRRM0001")) is REQUIRED


async def test_fallback_uses_first_non_system_service_and_last_writer():
    client = receiver()
    system, custom, later = ("00001800-0000-1000-8000-00805f9b34fb", "fallback", "later")
    client.services = _tool().FakeServices({
        "services": {
            system: ["system-write", "system-notify"],
            custom: ["first-write", "first-notify", "second-notify", "last-write"],
            later: ["later-write", "later-notify"],
        },
        "properties": {
            "system-write": ["write"], "system-notify": ["notify"],
            "first-write": ["write"], "first-notify": ["indicate"],
            "second-notify": ["notify"], "last-write": ["notify", "write-without-response"],
            "later-write": ["write"], "later-notify": ["notify"],
        },
    })
    _, controller = await build(client)
    await connect(controller)
    assert frames(client) == LEGACY_INIT
    assert [call.args[0].uuid for call in client.start_notify.await_args_list] == [
        "first-notify", "second-notify",
    ]
    assert all(call.args[0].uuid == "last-write" for call in client.write_gatt_char.await_args_list)
    assert all(not call.kwargs["response"] for call in client.write_gatt_char.await_args_list)


async def test_fallback_never_combines_roles_from_different_services():
    client = receiver()
    client.services = _tool().FakeServices({
        "services": {"first": ["first-notify"], "second": ["second-write", "second-notify"]},
        "properties": {
            "first-notify": ["notify"], "second-write": ["write"], "second-notify": ["notify"],
        },
    })
    _, controller = await build(client)
    with pytest.raises(BedNotConnectedError):
        await connect(controller)
    assert not frames(client)


@pytest.mark.parametrize(
    "model,axis,packet",
    [
        ("c5rn", "all_motors", "6e010056c5"),
        ("p2rm", "lift", "6e010043b2"),
        ("p2rm", "tilt", "6e01005bca"),
        ("e6rm", "motor_6", "6e010073e2"),
    ],
)
async def test_traced_optional_axis_sends_keep_then_end(model, axis, packet):
    client = receiver()
    _, controller = await build(client, model=model)
    await connect(controller)
    client.write_gatt_char.reset_mock()
    with virtual_clock():
        await controller.move_axis(axis, "up")
    assert frames(client) == [packet, packet, packet, RELEASE]


async def test_memory_slots_and_earm_yoga_use_separate_recall_and_save():
    client = receiver()
    _, controller = await build(client, model="3i")
    await connect(controller)
    assert controller.memory_slot_count == 5
    client.write_gatt_char.reset_mock()
    with virtual_clock():
        await controller.preset_memory(4)
        await controller.program_memory(4)
        await controller.preset_memory(5)
        await controller.program_memory(5)
    assert frames(client) == [
        "6e0100b221", RELEASE, "6e0100b322", RELEASE, "6e0100f463", RELEASE, "6e0100f564", RELEASE,
    ]

    client = receiver()
    _, controller = await build(client, model="earm")
    await connect(controller)
    client.write_gatt_char.reset_mock()
    yoga = next(spec for spec in controller.controller_button_specs if spec.key == "richmat_thomas_yoga")
    with virtual_clock():
        await yoga.press_fn(controller)
        await controller.tap(0xF1)
    assert frames(client) == ["6e010058c7", RELEASE, "6e0100f160", RELEASE]


async def test_older_typed_positions_and_both_zone_massage(monkeypatch):
    client = receiver()
    replies(client, version="6e900001ff")
    coordinator, controller = await build(client, model="4i_2")
    await connect(controller)
    notify(client, "6e9035")
    notify(client, "0a3d")
    assert coordinator.controller_state[ANGLE_KEYS["back"]] == 0
    notify(client, "6e90a013b1")
    assert coordinator.controller_state[INTENSITY_KEYS["head"]] == 3
    assert coordinator.controller_state[INTENSITY_KEYS["foot"]] == 2
    monkeypatch.setattr(controller, "follow_autonomous_move", AsyncMock())
    client.write_gatt_char.reset_mock()
    with virtual_clock():
        await controller.set_angle(0, 10)
        await controller.set_angle(1, 10)
        await controller.write_massage_intensity("head", 3)
    assert frames(client) == ["6e88340a34", "6e88380a38", "6e88a013a9"]


@pytest.mark.parametrize(
    "version,group,options,expected",
    [
        ("6e900001ff", "sync", ("mode1", "mode2", "mode3"),
         ["6e8814000a", "6e8818000e", "6e881c0012"]),
        ("6e900002ff", "split", ("mode1", "mode3"),
         ["6e20090b02010000a5", "6e20090b02010002a7"]),
    ],
)
async def test_numbered_mode_uses_typed_encoding_and_group_gate(version, group, options, expected):
    client = receiver()
    replies(client, version=version)
    _, controller = await build(client, model="4i", motor_group=group)
    await connect(controller)
    assert controller.motor_mode_options == options
    if version == "6e900001ff":
        notify(client, "6e09010078")
        assert controller.alarm_capability is None
    client.write_gatt_char.reset_mock()
    with virtual_clock():
        for option in options:
            await controller.set_motor_mode(option)
        if group == "split":
            with pytest.raises(ServiceValidationError):
                await controller.set_motor_mode("mode2")
    assert frames(client) == expected


async def test_calendar_keeps_occupied_slots_across_partial_refresh(monkeypatch):
    client = receiver()
    _, controller = await build(client, model="b1rn")
    await connect(controller)
    now = datetime(2023, 11, 14, 21, 13, 20, tzinfo=timezone(timedelta(hours=-1)))
    monkeypatch.setattr("homeassistant.util.dt.now", lambda: now)
    first_record = asyncio.Event()

    async def write(_characteristic, frame, *, response):
        if frame.hex() == "6e2008050100009c":
            notify(client, "6e200d0501020100")
            notify(client, "071e45818f")
            first_record.set()

    alarm = AlarmRequest(
        enabled=True, hour=7, minute=30, weekdays=(0,), wake_action="zero_g",
        reference_time=now, slot_provided=False,
    )
    client.write_gatt_char.reset_mock()
    client.write_gatt_char.side_effect = write
    with virtual_clock():
        first_refresh = asyncio.create_task(controller.refresh_calendar())
        await first_record.wait()
        with pytest.raises(ServiceValidationError) as error:
            await controller.check_alarm(alarm)
        assert error.value.translation_key == "alarm_refresh_needed"
        with pytest.raises(ServiceValidationError):
            await controller.configure_alarm(alarm)

        notify(client, "6e200d0501020200071e458190")
        await first_refresh

        # On the second refresh, only slot 1 arrives. Slot 2 is still occupied.
        await controller.refresh_calendar()
        await controller.check_alarm(alarm)
        await controller.configure_alarm(alarm)
        # Slot 3's write was submitted but a readback has not arrived yet.
        await controller.configure_alarm(alarm)
        await controller.configure_alarm(AlarmRequest(enabled=False, slot=2, reference_time=now))

    refresh = ["6e2008050100009c", "6e200c0802016553f100ff4d", "6e200d080301350b0e150d142b"]
    assert frames(client) == [
        *refresh, *refresh,
        "6e200d0501010300071e458190", "6e2008050100009c",
        "6e200d0501010400071e458191", "6e2008050100009c",
        "6e200805020102a0", "6e2008050100009c",
    ]
    assert set(controller.protocol_diagnostics["calendar_alarms"]) == {"1", "2"}

    await controller.stop_notify()
    client.write_gatt_char.side_effect = None
    await connect(controller)
    client.write_gatt_char.reset_mock()
    with pytest.raises(ServiceValidationError):
        await controller.configure_alarm(alarm)
    assert frames(client) == []


async def test_rgb_and_aroma_use_separate_live_pages():
    client = receiver()
    _, controller = await build(client, model="cfrm")
    await connect(controller)
    assert not controller.supports_light_timer
    notify(client, "6e0e00")
    notify(client, "037f")
    assert controller.supports_light_timer
    assert not any("light_lock" in spec.key for spec in controller.controller_button_specs)
    client.write_gatt_char.reset_mock()
    with virtual_clock():
        await controller.set_light_color((0, 127, 255))
        await controller.set_light_timer("300 s")
        await controller.set_light_timer("Always on")
    assert frames(client) == ["6e0cff00796e0d7ffff9", "6e0b012ca6", "6e0bffff77"]

    client = receiver()
    _, controller = await build(client, model="uyrm")
    await connect(controller)
    client.write_gatt_char.reset_mock()
    with virtual_clock():
        with pytest.raises(ServiceValidationError):
            await controller.richmat_mh_aroma(1, 1, 2)
        notify(client, "6e1a000189")
        await controller.richmat_mh_aroma(1, 1, 2)
    assert frames(client) == ["6e1b01008a", "6e1c01008b", "6e1d02008d"]


async def test_detection_probe_and_live_commands():
    client = receiver()
    _, controller = await build(client)
    await connect(controller)
    notify(client, "6e90")
    notify(client, "c101c0")
    client.write_gatt_char.reset_mock()
    with virtual_clock():
        await controller.start_detection()
        await controller.stop_detection()
    assert frames(client) == ["6e88c210c8", "6e88c220d8"]
