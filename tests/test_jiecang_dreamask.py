"""ERGOBALANCE 2.0 through the app picker, connected setup, entities and actions."""

from __future__ import annotations

import asyncio
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from bleak import BleakClient
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed.beds.jiecang.app import JiecangAppController
from custom_components.adjustable_bed.beds.jiecang.controller import JiecangProfileController
from custom_components.adjustable_bed.beds.jiecang.dreamask import DreamaskController
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.const import (
    BED_TYPE_JIECANG_APP,
    CONF_BED_TYPE,
    CONF_HAS_LIGHT,
    CONF_HAS_MASSAGE,
    CONF_JIECANG_APP_LAYOUT,
    CONF_JIECANG_APP_PROFILE,
    CONF_JIECANG_APP_TRANSPORT,
    CONF_PAIR_CHILDREN,
    CONF_PAIR_ID,
    CONF_PAIR_MEMBER_ADDRESSES,
    CONF_PAIR_MODE,
    CONF_SIDE,
    DOMAIN,
    PAIR_CONNECTION_MODE_CONCURRENT,
    PAIR_CONNECTION_MODE_SEQUENTIAL,
    PAIR_MODE_SEPARATE_ADDRESS,
    SIDE_LEFT,
    SIDE_RIGHT,
)
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.paired_coordinator import PairedBedCoordinator
from custom_components.adjustable_bed.runtime_data import entry_runtime
from tests.error_helpers import raises_key
from tests.form_helpers import NEW_BED_ROUTES, finish_new_bed, start_new_bed
from tests.pair_mode import CONF_PAIR_CONNECTION_MODE

_ADDRESS = "AA:BB:CC:DD:EE:FF"
_RELEASE = "f1f14e020000507e"
_SOFTWARE = "f2f20e02df04007e"
_ALARM = "f2f2510801012a061e060203b47e"
_SUFFIX = "-0000-1000-8000-00805f9b34fb"
_G1 = tuple("0000" + value + _SUFFIX for value in ("ff12", "ff01", "ff02", "ff06"))
_G3 = tuple("0000" + value + _SUFFIX for value in ("fe60", "fe61", "fe62", "fe63"))
_G2 = ("88121427-11e2-52a2-4615-ff00dec16800", *("88121427-11e2-52a2-4615-ff00dec16801",) * 2, None)

_BACK = ("f1f1010101037e", "f1f1020101047e")
_LEGS = ("f1f1030101057e", "f1f1040101067e")
_HEAD = ("f1f11901011b7e", "f1f11a01011c7e")
_LUMBAR = ("f1f11b01011d7e", "f1f11c01011e7e")
_SPLIT = {
    "back": _BACK, "legs": _LEGS,
    "right_back": ("f1f1200101227e", "f1f1210101237e"),
    "both_backs": ("f1f1230101257e", "f1f1240101267e"),
}
_LAYOUTS = {
    "standard_2": ("0300", {"back": _BACK, "legs": _LEGS, "both": ("f1f1050101077e", "f1f1060101087e")}),
    "standard_3_neck": ("4300", {"back": _BACK, "legs": _LEGS, "head": _HEAD}),
    "standard_3_lumbar": ("8300", {"back": _BACK, "legs": _LEGS, "lumbar": _LUMBAR}),
    "standard_3_hi_low": ("0301", {"back": _BACK, "legs": _LEGS, "bed_height": _HEAD}),
    "standard_3_split_upper": ("0b00", _SPLIT),
    "split_series": ("0f00", _SPLIT),
    "split_after_bilateral": ("0f00", _SPLIT),
    "standard_4_legacy": ("c300", {"back": _BACK, "legs": _LEGS, "head": _HEAD, "lumbar": _LUMBAR}),
    "standard_4_bilateral": ("3c00", {
        "back": ("f1f101020000037e", "f1f102020000047e"),
        "legs": ("f1f103020000057e", "f1f104020000067e"),
        "right_back": ("f1f120020000227e", "f1f121020000237e"),
        "both_backs": ("f1f123020000257e", "f1f124020000267e"),
        "right_legs": ("f1f12a0200002c7e", "f1f12b0200002d7e"),
        "both_legs": ("f1f12c0200002e7e", "f1f12d0200002f7e"),
    }),
}


@pytest.fixture
def dreamask_ble(mock_bleak_client, monkeypatch):
    async def pause(_delay, cancel):
        return cancel.is_set()

    monkeypatch.setattr(JiecangAppController, "_pause", staticmethod(pause))

    def build(
        hass, *, layout="auto", parts="0300", roles=(_G1,), software=_SOFTWARE,
        controls="09", legacy_massage=False, rgb="f2f25207332211ffffff01007e",
        legacy_light="123406000400020040", address=_ADDRESS, client=None, register=True,
    ):
        client = mock_bleak_client if client is None else client
        client.address = address
        discovered = []
        by_uuid = {}
        for service, output, notification, name in roles:
            chars = {}
            for uuid, properties in (
                (output, ["write"]), (notification, ["notify"]), (name, ["write", "notify"])
            ):
                if uuid is not None:
                    if uuid in chars:
                        chars[uuid].properties.extend(properties)
                    else:
                        chars[uuid] = SimpleNamespace(
                            uuid=uuid, properties=properties, handle=len(by_uuid) + len(chars) + 1,
                            descriptors=[], description="",
                        )
            by_uuid.update(chars)
            discovered.append(SimpleNamespace(
                uuid=service, characteristics=list(chars.values()), get_characteristic=chars.get,
            ))
        callbacks = {}
        client.services.__iter__ = lambda _self: iter(discovered)
        client.services.get_characteristic.side_effect = by_uuid.get
        client.services.get_service.side_effect = {s.uuid: s for s in discovered}.get

        async def subscribe(characteristic, callback):
            callbacks[characteristic.uuid] = callback

        def receive(hex_string):
            if callbacks:
                uuid, callback = next(iter(callbacks.items()))
                callback(by_uuid[uuid], bytearray.fromhex(hex_string))

        async def write(_target, frame, *, response):
            key = frame.hex()
            if key == "f1f100024000427e" and software is not None:
                receive(software)
            elif key == "f1f1000140417e":
                receive(f"f2f20f02{parts}007e")
                receive(f"f2f21101{controls}007e")
            elif key == "f1f100020100037e" and rgb is not None:
                receive(rgb)
            elif key == "f1f1000108097e" and legacy_light is not None:
                receive(legacy_light)
            elif key == "f1f1000110117e":
                receive(_ALARM)
            elif key.startswith(("f1f10a", "f1f10c")):
                receive("f2f2100103007e")

        client.start_notify.side_effect = subscribe
        client.write_gatt_char.side_effect = write
        entry = MockConfigEntry(
            domain=DOMAIN, title="ERGOBALANCE bed", unique_id=address,
            data={
                CONF_ADDRESS: address, CONF_NAME: "ERGOBALANCE bed",
                CONF_BED_TYPE: BED_TYPE_JIECANG_APP, CONF_JIECANG_APP_PROFILE: "dreamask_v2",
                CONF_JIECANG_APP_LAYOUT: layout, CONF_JIECANG_APP_TRANSPORT: "auto",
                CONF_HAS_LIGHT: True, CONF_HAS_MASSAGE: legacy_massage,
            },
        )
        if register:
            entry.add_to_hass(hass)
        return entry, client, receive

    return build


def _frames(client):
    return [call.args[1].hex() for call in client.write_gatt_char.await_args_list]


def _entity(hass, domain, name):
    registered = er.async_get(hass).async_get_entity_id(domain, DOMAIN, f"{_ADDRESS}_{name}")
    assert registered is not None, (domain, name)
    return registered


def _device(hass, entry):
    (device,) = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    return device.id


@pytest.mark.parametrize("route", NEW_BED_ROUTES)
async def test_app_picker_defaults_to_detection(hass, mock_bluetooth_service_info, route):
    flow = AdjustableBedConfigFlow()
    flow.context = {}
    flow.hass = hass
    flow._discovery_info = mock_bluetooth_service_info
    result = await start_new_bed(flow, route, BED_TYPE_JIECANG_APP)
    assert "dreamask_v2" in result["data_schema"].schema["choice"].config["options"]
    result = await flow.async_step_jiecang_family({"choice": "dreamask_v2"})
    schema = result["data_schema"]
    assert schema is not None
    values = schema({CONF_HAS_MASSAGE: True})
    with patch.object(
        flow, "_finish_with_verify", new=AsyncMock(return_value={"type": FlowResultType.CREATE_ENTRY}),
    ) as finish:
        await finish_new_bed(flow, await flow.async_step_profile_questions(values), {CONF_NAME: "Bed"})
    saved = finish.call_args.args[0]
    assert saved[CONF_JIECANG_APP_PROFILE] == "dreamask_v2"
    assert saved[CONF_JIECANG_APP_LAYOUT] == "auto"
    assert saved[CONF_HAS_MASSAGE] is True


@pytest.mark.parametrize("layout", _LAYOUTS)
async def test_layout_reports_enable_all_motor_entities(
    hass, dreamask_ble, mock_coordinator_connected, enable_custom_integrations, layout,
):
    flags, axes = _LAYOUTS[layout]
    entry, client, _ = dreamask_ble(
        hass, parts=flags, layout=layout if layout == "split_after_bilateral" else "auto",
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    entries = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    assert {row.unique_id.removeprefix(f"{_ADDRESS}_") for row in entries if row.domain == "cover"} == set(axes)
    for axis, pair in axes.items():
        for service, expected in zip(("open_cover", "close_cover"), pair, strict=True):
            client.write_gatt_char.reset_mock()
            await hass.services.async_call(
                "cover", service, {"entity_id": _entity(hass, "cover", axis)}, blocking=True,
            )
            frames = _frames(client)
            assert frames[-2:] == [_RELEASE, _RELEASE]
            assert set(frames[:-2]) == {expected}
            assert {call.args[0].uuid for call in client.write_gatt_char.await_args_list} == {_G1[1]}


@pytest.mark.parametrize("layout", _LAYOUTS)
async def test_layout_can_recall_and_save_both_memories(
    hass, dreamask_ble, mock_coordinator_connected, enable_custom_integrations, layout,
):
    flags, _ = _LAYOUTS[layout]
    entry, client, _ = dreamask_ble(
        hass, parts=flags, layout=layout if layout == "split_after_bilateral" else "auto",
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    client.write_gatt_char.reset_mock()
    await hass.services.async_call(
        "button", "press", {"entity_id": _entity(hass, "button", "preset_yoga")}, blocking=True,
    )
    assert _frames(client) == ["f1f1280200002a7e", _RELEASE]
    for slot, save in ((1, "f1f10a0200000c7e"), (2, "f1f10c0200000e7e")):
        button = _entity(hass, "button", f"program_memory_{slot}")
        client.write_gatt_char.reset_mock()
        await hass.services.async_call(
            DOMAIN, "press_confirmed", {"entity_id": button, "confirmed": True}, blocking=True,
        )
        assert _frames(client) == [save] * 3
        await hass.services.async_call(
            "button", "press", {"entity_id": _entity(hass, "button", f"preset_memory_{slot}")},
            blocking=True,
        )
        assert _frames(client)[-2:] == [
            "f1f10b0200000d7e" if slot == 1 else "f1f10d0200000f7e", _RELEASE,
        ]


async def test_save_memory_requires_confirmation(
    hass, dreamask_ble, mock_coordinator_connected, enable_custom_integrations,
):
    entry, client, _ = dreamask_ble(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    client.write_gatt_char.reset_mock()
    with raises_key("button_confirmation_required", ServiceValidationError):
        await hass.services.async_call(
            "button", "press", {"entity_id": _entity(hass, "button", "program_memory_1")}, blocking=True,
        )
    assert not _frames(client)


@pytest.mark.parametrize(
    ("parts", "zones", "mode", "stop"),
    [
        ("0300", {"head": "f1f1120208031f7e", "foot": "f1f114020803217e"}, "f1f116010a217e", "f1f11101081a7e"),
        ("0f00", {"left": "f1f1120208031f7e", "right": "f1f1220208032f7e", "foot": "f1f114020803217e"}, "f1f116010a217e", "f1f11101081a7e"),
        ("3c00", {"left": "f1f112020003177e", "right": "f1f122020003277e"}, "f1f116020000187e", "f1f111020000137e"),
    ],
)
async def test_massage_light_alarm_feedback_and_actions(
    hass, dreamask_ble, mock_coordinator_connected, enable_custom_integrations, parts, zones, mode, stop,
):
    entry, client, receive = dreamask_ble(hass, parts=parts)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    divided = parts == "3c00"
    light = _entity(hass, "light", "under_bed_lights")
    assert hass.states.get(light).state == "on"
    assert hass.states.get(light).attributes["supported_color_modes"] == (["onoff"] if divided else ["rgb"])
    client.write_gatt_char.reset_mock()
    await hass.services.async_call("light", "toggle", {"entity_id": light}, blocking=True)
    assert _frames(client) == ["f1f15207332211ffff7800357e", "f1f10f020000117e", "f1f14e004e7e", _RELEASE]
    if not divided:
        receive("f2f2530100007e")
        await hass.async_block_till_done()
        timer = _entity(hass, "select", "light_timer")
        auto_light = _entity(hass, "switch", "automatic_light")
        assert hass.states.get(auto_light).state == "on"
        client.write_gatt_char.reset_mock()
        await hass.services.async_call("switch", "turn_off", {"entity_id": auto_light}, blocking=True)
        await hass.services.async_call(
            "select", "select_option", {"entity_id": timer, "option": "600"}, blocking=True,
        )
        await hass.services.async_call(
            "light", "turn_on", {"entity_id": light, "rgb_color": [1, 2, 3]}, blocking=True,
        )
        assert _frames(client) == [
            "f1f1290200002b7e", "f1f15207332211640258017e7e", "f1f15207030201640258011e7e",
        ]

    for zone, expected in zones.items():
        entity_id = _entity(hass, "number", f"massage_{zone}_intensity")
        assert float(hass.states.get(entity_id).state) == (3 if zone in ("left", "head") else 1)
        client.write_gatt_char.reset_mock()
        await hass.services.async_call(
            "number", "set_value", {"entity_id": entity_id, "value": 2}, blocking=True,
        )
        assert _frames(client) == [expected, *([_RELEASE] if divided else [])]

    client.write_gatt_char.reset_mock()
    for control in ("massage_mode_step", "massage_all_off"):
        await hass.services.async_call(
            "button", "press", {"entity_id": _entity(hass, "button", control)}, blocking=True,
        )
    assert _frames(client) == [mode, _RELEASE, stop]

    alarm = _entity(hass, "sensor", "dreamask_alarm_time")
    assert hass.states.get(alarm).state == "06:30"
    receive("f2f2510801012a184406ff03007e")
    await hass.async_block_till_done()
    assert hass.states.get(alarm).state == "06:30"
    receive("f2f2510800012a171e060203007e")
    await hass.async_block_till_done()
    assert hass.states.get(alarm).state == "07:00"

    device = _device(hass, entry)
    client.write_gatt_char.reset_mock()
    await hass.services.async_call(
        DOMAIN, "set_alarm", {
            "device_id": device, "enabled": True, "time": "06:30:00",
            "weekdays": ["monday", "wednesday", "friday"], "wake_action": "yoga",
            "head_massage_level": 2, "foot_massage_level": 3,
        }, blocking=True,
    )
    assert _frames(client) == ["f1f1510801012a061e060203b47e"]
    client.write_gatt_char.reset_mock()
    await hass.services.async_call(
        DOMAIN, "jiecang_wake", {"device_id": device, "preset": "yoga"}, blocking=True,
    )
    await hass.services.async_call(DOMAIN, "jiecang_stop_wake", {"device_id": device}, blocking=True)
    assert _frames(client) == ["f1f1280200002a7e"] * 3 + [_RELEASE] * 3 + ["f1f11101081a7e"]


@pytest.mark.parametrize(
    ("software", "controls", "automatic_light"),
    [
        ("f2f20e020804007e", "00", False),
        ("f2f20e020404007e", "08", True),
        ("f2f20e020400007e", "08", False),
    ],
)
async def test_capability_refusals(
    hass, dreamask_ble, mock_coordinator_connected, enable_custom_integrations,
    software, controls, automatic_light,
):
    entry, _, _ = dreamask_ble(hass, software=software, controls=controls)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    registry = er.async_get(hass)
    assert registry.async_get_entity_id("button", DOMAIN, f"{_ADDRESS}_preset_yoga") is None
    assert registry.async_get_entity_id("button", DOMAIN, f"{_ADDRESS}_program_memory_1") is None
    assert registry.async_get_entity_id("number", DOMAIN, f"{_ADDRESS}_massage_head_intensity") is None
    assert bool(registry.async_get_entity_id("light", DOMAIN, f"{_ADDRESS}_under_bed_lights")) == (controls == "08")
    assert bool(registry.async_get_entity_id("button", DOMAIN, f"{_ADDRESS}_dreamask_automatic_light")) == automatic_light


@pytest.mark.parametrize(
    ("roles", "name", "destination", "frame"),
    [
        ((_G1,), "ABCDEFGHIJ", _G1[3], "4142434445464748494a"),
        ((_G3,), "ABCDEFGHI", _G3[3], "01fc0709414243444546474849"),
        ((_G3,), "ABCDEFGHIJKLMNOP", _G3[3], "01fc07104142434445464748494a4b4c4d4e4f50"),
        ((_G1, _G3), "ABCDEFGHIJ", _G3[3], "4142434445464748494a"),
        ((_G3, (_G1[0], None, None, _G1[3])), "Bed", _G1[3], "01fc0703426564"),
    ],
)
async def test_rename_uses_current_name_destination_and_encoding(
    hass, dreamask_ble, mock_coordinator_connected, enable_custom_integrations, roles, name,
    destination, frame,
):
    entry, client, _ = dreamask_ble(hass, roles=roles, layout="standard_2")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    device = _device(hass, entry)
    client.write_gatt_char.reset_mock()
    if roles[0] == _G3:
        for bad in ("ABCDEFGHIJ", "ABCDEFGHIJKLMNO"):
            with raises_key("dreamask_name_length", ServiceValidationError):
                await hass.services.async_call(
                    DOMAIN, "rename", {"device_id": device, "name": bad}, blocking=True,
                )
        assert not _frames(client)
    await hass.services.async_call(
        DOMAIN, "rename", {"device_id": device, "name": name}, blocking=True,
    )
    assert [(call.args[0].uuid, call.args[1].hex()) for call in client.write_gatt_char.await_args_list] == [
        (destination, frame), (destination, frame),
    ]


async def test_g2_saved_address_uses_fresh_shared_role_without_startup(
    hass, dreamask_ble, mock_coordinator_connected, enable_custom_integrations,
):
    entry, client, _ = dreamask_ble(hass, roles=(_G2,), layout="standard_2")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert not _frames(client)
    assert client.start_notify.await_args.args[0].uuid == _G2[2]
    await hass.services.async_call(
        "cover", "open_cover", {"entity_id": _entity(hass, "cover", "back")}, blocking=True,
    )
    assert all(call.args[0].uuid == _G2[1] for call in client.write_gatt_char.await_args_list)
    assert _frames(client)[-2:] == [_RELEASE, _RELEASE]
    client.write_gatt_char.reset_mock()
    await hass.services.async_call(
        DOMAIN, "jiecang_wake", {"device_id": _device(hass, entry), "preset": "flat"}, blocking=True,
    )
    assert _frames(client) == ["f1f10801010a7e"] * 5 + [_RELEASE] * 2


async def test_rebound_link_cannot_receive_movement_refresh_or_release(
    hass, dreamask_ble, mock_coordinator_connected, enable_custom_integrations,
):
    entry, client, _ = dreamask_ble(hass, layout="standard_2")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = entry_runtime(hass, entry.entry_id)
    controller = coordinator.controller
    assert isinstance(controller, DreamaskController)
    replacement = MagicMock(is_connected=True, services=client.services, write_gatt_char=AsyncMock())
    started = asyncio.Event()

    async def swap(_target, _data, *, response):
        coordinator._client = replacement
        controller._select_transport()
        started.set()

    client.write_gatt_char.reset_mock()
    client.write_gatt_char.side_effect = swap
    try:
        with raises_key("bed_not_connected", BedNotConnectedError):
            await controller.move_back_up()
    finally:
        coordinator._client = client
    assert started.is_set()
    assert _frames(client) == [_BACK[0]]
    replacement.write_gatt_char.assert_not_awaited()


async def test_interrupted_cover_releases_on_its_original_gatt_role(
    hass, dreamask_ble, mock_coordinator_connected, enable_custom_integrations,
):
    entry, client, _ = dreamask_ble(hass, roles=(_G3,))
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = entry_runtime(hass, entry.entry_id)

    async def interrupt(_target, frame, *, response):
        if frame.hex() == _BACK[0]:
            coordinator.cancel_command.set()

    client.write_gatt_char.reset_mock()
    client.write_gatt_char.side_effect = interrupt
    await hass.services.async_call(
        "cover", "open_cover", {"entity_id": _entity(hass, "cover", "back")}, blocking=True,
    )
    assert _frames(client) == [_BACK[0], _RELEASE, _RELEASE]
    assert {call.args[0].uuid for call in client.write_gatt_char.await_args_list} == {_G3[1]}


async def test_last_output_bootstraps_g2_using_current_g1_readiness(
    hass, dreamask_ble, mock_coordinator_connected, enable_custom_integrations,
):
    entry, client, _ = dreamask_ble(hass, roles=(_G1, _G2))
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert len(_frames(client)) == 14
    assert all(call.args[0].uuid == _G2[1] for call in client.write_gatt_char.await_args_list)
    assert [call.args[0].uuid for call in client.start_notify.await_args_list] == [_G2[2], _G1[2]]


@pytest.mark.parametrize(("service", "fields", "error"), [
    ("goto_preset", {"preset": 1}, "invalid_preset_number"),
    ("save_preset", {"preset": 2, "confirmed": True}, "memory_programming_not_supported"),
])
async def test_manual_layout_does_not_grant_memory_before_software_reply(
    hass, dreamask_ble, mock_coordinator_connected, mock_establish_connection,
    enable_custom_integrations, service, fields, error,
):
    first, left, second, right, receive = await _setup_two_dreamask_beds(
        hass, dreamask_ble, mock_establish_connection, layout="standard_2", software=None,
    )
    call = {"device_id": [_device(hass, first), _device(hass, second)], **fields}
    with raises_key(error, ServiceValidationError):
        await hass.services.async_call(DOMAIN, service, call, blocking=True)
    assert not _frames(left) and not _frames(right)
    receive("f2f20e0106007e")
    await hass.async_block_till_done()
    await hass.services.async_call(DOMAIN, service, call, blocking=True)
    assert _frames(left) == _frames(right)
    assert _frames(right)


async def test_wake_stop_retires_massage_levels_even_without_feedback(
    hass, dreamask_ble, mock_coordinator_connected, enable_custom_integrations,
):
    entry, client, receive = dreamask_ble(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    zones = [_entity(hass, "number", f"massage_{zone}_intensity") for zone in ("head", "foot")]
    assert [float(hass.states.get(zone).state) for zone in zones] == [3, 1]
    client.write_gatt_char.reset_mock()
    await hass.services.async_call(
        DOMAIN, "jiecang_stop_wake", {"device_id": _device(hass, entry)}, blocking=True,
    )
    assert _frames(client) == ["f1f11101081a7e"]
    receive(_ALARM)
    await hass.async_block_till_done()
    assert [float(hass.states.get(zone).state) for zone in zones] == [0, 0]


async def test_auto_layout_waits_for_all_reports_before_showing_motors(
    hass, dreamask_ble, mock_coordinator_connected, enable_custom_integrations,
):
    entry, client, receive = dreamask_ble(hass)
    original_write = client.write_gatt_char.side_effect

    async def withhold_hardware(target, frame, *, response):
        if frame.hex() != "f1f1000140417e":
            await original_write(target, frame, response=response)

    client.write_gatt_char.side_effect = withhold_hardware
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    registry = er.async_get(hass)
    assert registry.async_get_entity_id("cover", DOMAIN, f"{_ADDRESS}_back") is None

    receive("f2f20f020301007e")
    assert registry.async_get_entity_id("cover", DOMAIN, f"{_ADDRESS}_bed_height") is None
    receive("f2f2110109007e")
    await hass.async_block_till_done()
    assert hass.states.get(_entity(hass, "cover", "bed_height")).state != "unavailable"
    assert registry.async_get_entity_id("cover", DOMAIN, f"{_ADDRESS}_head") is None


@pytest.mark.parametrize("massage", [False, True])
async def test_legacy_software_uses_setup_massage_choice(
    hass, dreamask_ble, mock_coordinator_connected, enable_custom_integrations, massage,
):
    entry, client, _ = dreamask_ble(hass, software="f2f20e0106007e", legacy_massage=massage)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    registry = er.async_get(hass)
    assert bool(registry.async_get_entity_id("number", DOMAIN, f"{_ADDRESS}_massage_head_intensity")) == massage
    assert hass.states.get(_entity(hass, "button", "dreamask_automatic_light")).state != "unavailable"
    assert registry.async_get_entity_id("cover", DOMAIN, f"{_ADDRESS}_both") is not None
    client.write_gatt_char.reset_mock()
    await hass.services.async_call(
        DOMAIN, "jiecang_wake", {
            "device_id": _device(hass, entry), "preset": "memory_2", "head_level": int(massage),
        }, blocking=True,
    )
    prelude = ["f1f1120208021e7e"] * 3 + ["f1f14e004e7e"] * 3 if massage else []
    assert _frames(client) == prelude + ["f1f10d0200000f7e"] * 5 + [_RELEASE] * 3


async def test_alarm_wake_fallback_does_not_reemit_out_of_range_readback(
    hass, dreamask_ble, mock_coordinator_connected, enable_custom_integrations,
):
    entry, client, receive = dreamask_ble(hass, software="f2f20e024104007e")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    alarm = _entity(hass, "sensor", "dreamask_alarm_time")
    receive("f2f251080101020619030002007e")
    receive("f2f25108010102180f060a02007e")
    await hass.async_block_till_done()
    state = hass.states.get(alarm)
    assert state.state == "06:15"
    assert state.attributes["alarm_wake_action"] == "memory_1"

    device = _device(hass, entry)
    client.write_gatt_char.reset_mock()
    await hass.services.async_call(
        DOMAIN, "set_alarm", {
            "device_id": device, "enabled": True, "time": "06:15:00", "wake_action": "memory_1",
        }, blocking=True,
    )
    assert _frames(client) == ["f1f15108010000060f030000727e"]
    receive("f2f20e020104007e")
    await hass.async_block_till_done()
    assert hass.states.get(alarm).attributes["alarm_wake_action"] == "flat"


async def test_extended_memory_flags_cap_at_two_even_when_m3_is_set(
    hass, dreamask_ble, mock_coordinator_connected, enable_custom_integrations,
):
    entry, _, _ = dreamask_ble(hass, software="f2f20e020020007e")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert _entity(hass, "button", "preset_memory_1")
    assert _entity(hass, "button", "preset_memory_2")
    assert er.async_get(hass).async_get_entity_id("button", DOMAIN, f"{_ADDRESS}_preset_memory_3") is None


async def test_automatic_light_toggle_before_feedback_and_switch_after_report(
    hass, dreamask_ble, mock_coordinator_connected, enable_custom_integrations,
):
    entry, client, receive = dreamask_ble(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    registry = er.async_get(hass)
    assert registry.async_get_entity_id("switch", DOMAIN, f"{_ADDRESS}_automatic_light") is None
    toggle = _entity(hass, "button", "dreamask_automatic_light")
    client.write_gatt_char.reset_mock()
    for _ in range(2):
        await hass.services.async_call("button", "press", {"entity_id": toggle}, blocking=True)
    assert _frames(client) == ["f1f1290200002b7e"] * 2
    assert registry.async_get_entity_id("switch", DOMAIN, f"{_ADDRESS}_automatic_light") is None

    receive("f2f2530100007e")
    await hass.async_block_till_done()
    switch = _entity(hass, "switch", "automatic_light")
    assert hass.states.get(switch).state == "on"
    client.write_gatt_char.reset_mock()
    await hass.services.async_call("switch", "turn_on", {"entity_id": switch}, blocking=True)
    assert not _frames(client)
    await hass.services.async_call("switch", "turn_off", {"entity_id": switch}, blocking=True)
    assert _frames(client) == ["f1f1290200002b7e"]
    receive("f2f2530100007e")
    await hass.async_block_till_done()
    assert hass.states.get(switch).state == "on"

    async def same_state_report(_target, _frame, *, response):
        receive("f2f2530100007e")

    client.write_gatt_char.side_effect = same_state_report
    await hass.services.async_call("switch", "turn_off", {"entity_id": switch}, blocking=True)
    assert hass.states.get(switch).state == "on"


@pytest.mark.parametrize("legacy_feedback", [True, False])
async def test_light_power_without_rgb_settings(
    hass, dreamask_ble, mock_coordinator_connected, enable_custom_integrations, legacy_feedback,
):
    entry, client, _ = dreamask_ble(
        hass, rgb=None, legacy_light="123406000400020040" if legacy_feedback else None,
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    light = _entity(hass, "light", "under_bed_lights")
    assert hass.states.get(light).state == ("on" if legacy_feedback else "unknown")
    client.write_gatt_char.reset_mock()

    for service, frame, state in (
        ("toggle", "f1f15207ffffff00000000567e" if legacy_feedback else "f1f15207ffffff00000001577e",
         "off" if legacy_feedback else "unknown"),
        ("turn_on", "f1f15207ffffff00000001577e", "on"),
        ("turn_off", "f1f15207ffffff00000000567e", "off"),
    ):
        client.write_gatt_char.reset_mock()
        await hass.services.async_call("light", service, {"entity_id": light}, blocking=True)
        assert _frames(client) == [frame, "f1f10f020000117e", "f1f14e004e7e", _RELEASE]
        assert hass.states.get(light).state == state


def _receiver_client():
    return MagicMock(
        spec=BleakClient, is_connected=True, mtu_size=23, start_notify=AsyncMock(),
        stop_notify=AsyncMock(), disconnect=AsyncMock(), write_gatt_char=AsyncMock(),
    )


async def _setup_two_dreamask_beds(hass, dreamask_ble, establish, **second_options):
    first, first_client, _ = dreamask_ble(hass)
    assert await hass.config_entries.async_setup(first.entry_id)
    await hass.async_block_till_done()
    second, second_client, receive = dreamask_ble(
        hass, address="AA:BB:CC:DD:EE:FE", client=_receiver_client(), **second_options,
    )
    establish.side_effect = [second_client]
    assert await hass.config_entries.async_setup(second.entry_id)
    await hass.async_block_till_done()
    assert first.state is second.state is ConfigEntryState.LOADED
    first_client.write_gatt_char.reset_mock()
    second_client.write_gatt_char.reset_mock()
    return first, first_client, second, second_client, receive


@pytest.mark.parametrize(("request_data", "software"), [
    ({"preset": "memory_2"}, "f2f20e024104007e"),
    ({"preset": "flat", "head_level": 1}, "f2f20e02de04007e"),
])
async def test_invalid_second_receiver_prevents_every_wake_write(
    hass, dreamask_ble, mock_coordinator_connected, mock_establish_connection,
    enable_custom_integrations, request_data, software,
):
    first, first_client, second, second_client, _ = await _setup_two_dreamask_beds(
        hass, dreamask_ble, mock_establish_connection, software=software,
    )
    with raises_key("option_unavailable", ServiceValidationError):
        await hass.services.async_call(
            DOMAIN, "jiecang_wake", {
                "device_id": [_device(hass, first), _device(hass, second)], **request_data,
            }, blocking=True,
        )
    assert not _frames(first_client)
    assert not _frames(second_client)


async def test_stop_during_second_receiver_check_retires_first_wake_request(
    hass, dreamask_ble, mock_coordinator_connected, mock_establish_connection,
    enable_custom_integrations,
):
    first, first_client, second, second_client, _ = await _setup_two_dreamask_beds(
        hass, dreamask_ble, mock_establish_connection,
    )
    first_id, second_id = _device(hass, first), _device(hass, second)
    coordinator = entry_runtime(hass, second.entry_id)
    execute = coordinator.async_execute_controller_command
    validating = asyncio.Event()
    proceed = asyncio.Event()

    async def delay_second_check(action, **kwargs):
        if kwargs.get("resource") == "configuration":
            validating.set()
            await proceed.wait()
        await execute(action, **kwargs)

    with patch.object(coordinator, "async_execute_controller_command", side_effect=delay_second_check):
        pending = hass.async_create_task(hass.services.async_call(
            DOMAIN, "jiecang_wake", {"device_id": [first_id, second_id], "preset": "yoga"},
            blocking=True,
        ))
        try:
            await asyncio.wait_for(validating.wait(), 1)
            await hass.services.async_call(DOMAIN, "stop_all", {"device_id": first_id}, blocking=True)
        finally:
            proceed.set()
            await pending
    assert _frames(first_client) == [_RELEASE, _RELEASE]
    assert all(call.args[0].uuid == _G1[1] for call in first_client.write_gatt_char.await_args_list)
    assert _frames(second_client) == ["f1f1280200002a7e"] * 3 + [_RELEASE] * 3


@pytest.mark.parametrize("unexpected", [False, True])
async def test_automatic_light_entities_keep_their_ids_across_reconnect(
    hass, dreamask_ble, mock_coordinator_connected, mock_establish_connection,
    enable_custom_integrations, unexpected,
):
    entry, client, receive = dreamask_ble(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    first_role, first_callback = client.start_notify.await_args.args
    toggle = _entity(hass, "button", "dreamask_automatic_light")
    receive("f2f2530100007e")
    await hass.async_block_till_done()
    switch = _entity(hass, "switch", "automatic_light")
    registry = er.async_get(hass)
    registry.async_update_entity(switch, name="Auto light on our bed")
    registry.async_update_entity(toggle, name="Toggle our auto light")
    assert hass.states.get(switch).state == "on"
    assert hass.states.get(toggle).state == "unavailable"

    coordinator = entry_runtime(hass, entry.entry_id)
    if unexpected:
        client.is_connected = False
        with patch.object(coordinator, "_auto_reconnect_enabled", return_value=False):
            coordinator._on_disconnect(client)
    else:
        await coordinator.async_disconnect()
    await hass.async_block_till_done()
    assert hass.states.get(switch).state == "unavailable"
    assert hass.states.get(toggle).state != "unavailable"
    client.write_gatt_char.reset_mock()
    try:
        await hass.services.async_call("switch", "turn_off", {"entity_id": switch}, blocking=True)
    except ServiceValidationError as err:
        assert err.translation_key == "option_unavailable"
    assert mock_establish_connection.await_count == 1
    assert not _frames(client)

    await hass.services.async_call("button", "press", {"entity_id": toggle}, blocking=True)
    await hass.async_block_till_done()
    assert mock_establish_connection.await_count == 2
    assert _frames(client).count("f1f1290200002b7e") == 1
    assert hass.states.get(switch).state == "unavailable"
    assert hass.states.get(toggle).state != "unavailable"

    # The old subscription may still have a queued callback after reconnect.
    first_callback(first_role, bytearray.fromhex("f2f2530100007e"))
    await hass.async_block_till_done()
    assert hass.states.get(switch).state == "unavailable"
    receive("f2f2530100007e")
    await hass.async_block_till_done()
    assert hass.states.get(switch).state == "on"
    assert hass.states.get(toggle).state == "unavailable"
    assert registry.async_get(switch).name == "Auto light on our bed"
    assert registry.async_get(toggle).name == "Toggle our auto light"

    client.write_gatt_char.reset_mock()
    await hass.services.async_call("switch", "turn_off", {"entity_id": switch}, blocking=True)
    assert _frames(client) == ["f1f1290200002b7e"]


async def test_accepted_automatic_light_press_survives_feedback_during_reconnect(
    hass, dreamask_ble, mock_coordinator_connected, mock_establish_connection,
    enable_custom_integrations,
):
    entry, client, receive = dreamask_ble(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    toggle = _entity(hass, "button", "dreamask_automatic_light")
    receive("f2f2530100007e")
    await hass.async_block_till_done()
    switch = _entity(hass, "switch", "automatic_light")
    await entry_runtime(hass, entry.entry_id).async_disconnect()
    await hass.async_block_till_done()
    assert hass.states.get(toggle).state != "unavailable"

    subscribe = client.start_notify.side_effect

    async def subscribe_with_feedback(characteristic, callback):
        await subscribe(characteristic, callback)
        receive("f2f2530100007e")

    client.start_notify.side_effect = subscribe_with_feedback
    client.write_gatt_char.reset_mock()
    await hass.services.async_call("button", "press", {"entity_id": toggle}, blocking=True)
    await hass.async_block_till_done()

    assert mock_establish_connection.await_count == 2
    assert _frames(client).count("f1f1290200002b7e") == 1
    assert hass.states.get(switch).state == "off"
    assert hass.states.get(toggle).state == "unavailable"


@pytest.mark.parametrize(("feedback", "error"), [
    (_SOFTWARE, None),
    ("f2f20e024104007e", "option_unavailable"),
    (None, "dreamask_wake_capabilities_unknown"),
])
async def test_wake_waits_for_second_receivers_current_software_report(
    hass, dreamask_ble, mock_coordinator_connected, mock_establish_connection,
    enable_custom_integrations, feedback, error,
):
    first, first_client, second, second_client, receive = await _setup_two_dreamask_beds(
        hass, dreamask_ble, mock_establish_connection, layout="standard_2", software=None,
    )

    controller = entry_runtime(hass, second.entry_id).controller
    assert isinstance(controller, DreamaskController)
    validate = controller.async_validate_wake
    checking = asyncio.Event()

    async def start_check(*args):
        checking.set()
        return await validate(*args)

    with (
        patch.object(controller, "async_validate_wake", side_effect=start_check),
        patch("custom_components.adjustable_bed.beds.base.LIGHT_REPORT_WAIT_SECONDS", 0.2)
        if feedback is None else nullcontext(),
    ):
        pending = hass.async_create_task(hass.services.async_call(
            DOMAIN, "jiecang_wake", {
                "device_id": [_device(hass, first), _device(hass, second)], "preset": "memory_2",
            }, blocking=True,
        ))
        try:
            await asyncio.wait_for(checking.wait(), 1)
            assert not _frames(first_client)
            assert not _frames(second_client)
            if feedback is not None:
                receive(feedback)
            if error is None:
                await pending
            else:
                with raises_key(error, ServiceValidationError):
                    await pending
        finally:
            if not pending.done():
                pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)

    expected = ["f1f10d0200000f7e"] * 5 + [_RELEASE] * 3 if error is None else []
    assert _frames(first_client) == expected
    assert _frames(second_client) == expected


async def test_wake_rejects_replacement_of_a_checked_link_even_with_same_client(
    hass, dreamask_ble, mock_coordinator_connected, mock_establish_connection,
    enable_custom_integrations,
):
    first, first_client, second, second_client, _ = await _setup_two_dreamask_beds(
        hass, dreamask_ble, mock_establish_connection,
    )
    left = entry_runtime(hass, first.entry_id)
    right = entry_runtime(hass, second.entry_id)
    assert isinstance(right.controller, DreamaskController)
    validate = right.controller.async_validate_wake

    async def connect_first_again(*args, **kwargs):
        first_client.is_connected = True
        return first_client

    async def replace_first_link(*args):
        assert not _frames(first_client)
        assert await left.async_disconnect()
        mock_establish_connection.side_effect = connect_first_again
        assert await left.async_connect()
        assert left.client is first_client
        first_client.write_gatt_char.reset_mock()
        return await validate(*args)

    with (
        patch.object(right.controller, "async_validate_wake", side_effect=replace_first_link),
        raises_key("bed_changed", ServiceValidationError),
    ):
        await hass.services.async_call(DOMAIN, "jiecang_wake", {
            "device_id": [_device(hass, first), _device(hass, second)], "preset": "memory_2",
        }, blocking=True)
    assert not _frames(first_client)
    assert not _frames(second_client)


async def _setup_dreamask_pair(hass, dreamask_ble, establish, find_device, *, right_layout, mode):
    right_address = "AA:BB:CC:DD:EE:FE"
    left, left_client, _ = dreamask_ble(hass, layout="standard_2", register=False)
    right, right_client, _ = dreamask_ble(
        hass, address=right_address, layout=right_layout, client=_receiver_client(), register=False,
    )
    clients = {_ADDRESS: left_client, right_address: right_client}
    find_device.side_effect = lambda _hass, address, *args, **kwargs: SimpleNamespace(
        address=address, name="ERGOBALANCE", details={"source": "local"},
    )

    async def connect(_cls, device, *args, **kwargs):
        client = clients[device.address]
        client.is_connected = True
        return client

    for client in clients.values():
        async def disconnect(current=client):
            current.is_connected = False

        client.disconnect.side_effect = disconnect
    establish.side_effect = connect
    entry = MockConfigEntry(domain=DOMAIN, title="ERGOBALANCE pair", version=4, data={
        CONF_PAIR_ID: "ergobalance-pair",
        CONF_PAIR_MODE: PAIR_MODE_SEPARATE_ADDRESS,
        CONF_PAIR_CONNECTION_MODE: mode,
        CONF_PAIR_MEMBER_ADDRESSES: list(clients),
        CONF_BED_TYPE: BED_TYPE_JIECANG_APP,
        CONF_NAME: "ERGOBALANCE pair",
        CONF_PAIR_CHILDREN: [
            {**left.data, CONF_SIDE: SIDE_LEFT},
            {**right.data, CONF_SIDE: SIDE_RIGHT},
        ],
    })
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    runtime = entry_runtime(hass, entry.entry_id)
    assert isinstance(runtime, PairedBedCoordinator)
    assert runtime.connection_mode == mode
    registry = dr.async_get(hass)
    parent = registry.async_get_device_by_identifier((DOMAIN, "ergobalance-pair"), entry.entry_id)
    assert parent is not None
    left_device = registry.async_get_child_device_by_identifier((DOMAIN, _ADDRESS), entry.entry_id)
    assert left_device is not None
    left_client.write_gatt_char.reset_mock()
    right_client.write_gatt_char.reset_mock()
    return parent.id, left_device.id, left_client, right_client


@pytest.mark.parametrize(("right_layout", "request_data"), [
    ("standard_2", {"preset": "memory_2"}),
    ("standard_2", {"head_level": 1}),
    ("auto", {"preset": "flat"}),
])
async def test_sequential_pair_blocks_both_wakes_when_either_needs_live_options(
    hass, dreamask_ble, mock_coordinator_connected, mock_establish_connection,
    mock_async_ble_device_from_address, enable_custom_integrations, right_layout, request_data,
):
    parent, _, left, right = await _setup_dreamask_pair(
        hass, dreamask_ble, mock_establish_connection, mock_async_ble_device_from_address,
        right_layout=right_layout, mode=PAIR_CONNECTION_MODE_SEQUENTIAL,
    )
    mock_establish_connection.reset_mock()
    with raises_key("dreamask_wake_sequential", ServiceValidationError):
        await hass.services.async_call(
            DOMAIN, "jiecang_wake", {"device_id": parent, **request_data}, blocking=True,
        )
    assert not _frames(left)
    assert not _frames(right)
    mock_establish_connection.assert_not_awaited()


async def test_sequential_pair_keeps_manual_flat_and_one_side_memory_wakes(
    hass, dreamask_ble, mock_coordinator_connected, mock_establish_connection,
    mock_async_ble_device_from_address, enable_custom_integrations,
):
    parent, left_device, left, right = await _setup_dreamask_pair(
        hass, dreamask_ble, mock_establish_connection, mock_async_ble_device_from_address,
        right_layout="standard_2", mode=PAIR_CONNECTION_MODE_SEQUENTIAL,
    )
    await hass.services.async_call(DOMAIN, "jiecang_wake", {"device_id": parent}, blocking=True)
    for client in (left, right):
        assert _frames(client)[-7:] == ["f1f10801010a7e"] * 5 + [_RELEASE] * 2
        client.write_gatt_char.reset_mock()
    mock_establish_connection.reset_mock()

    await hass.services.async_call(
        DOMAIN, "jiecang_wake", {"device_id": left_device, "preset": "memory_2"}, blocking=True,
    )
    assert _frames(left)[-8:] == ["f1f10d0200000f7e"] * 5 + [_RELEASE] * 3
    assert not _frames(right)
    assert mock_establish_connection.await_count == 1


async def test_concurrent_pair_keeps_both_memory_wakes(
    hass, dreamask_ble, mock_coordinator_connected, mock_establish_connection,
    mock_async_ble_device_from_address, enable_custom_integrations,
):
    parent, _, left, right = await _setup_dreamask_pair(
        hass, dreamask_ble, mock_establish_connection, mock_async_ble_device_from_address,
        right_layout="auto", mode=PAIR_CONNECTION_MODE_CONCURRENT,
    )
    await hass.services.async_call(
        DOMAIN, "jiecang_wake", {"device_id": parent, "preset": "memory_2"}, blocking=True,
    )
    for client in (left, right):
        assert _frames(client)[-8:] == ["f1f10d0200000f7e"] * 5 + [_RELEASE] * 3


@pytest.mark.parametrize("receiver", ["first", "second"])
async def test_yoga_is_rechecked_after_the_wake_delay(
    hass, dreamask_ble, mock_establish_connection, mock_coordinator_connected,
    enable_custom_integrations, receiver,
):
    first, left, second, right, _ = await _setup_two_dreamask_beds(
        hass, dreamask_ble, mock_establish_connection,
    )
    controller = entry_runtime(hass, first.entry_id).controller
    assert isinstance(controller, DreamaskController)
    client = left if receiver == "first" else right
    channel, receive = client.start_notify.await_args.args

    async def finish_delay(_milliseconds, _cancel):
        assert not _frames(left) and not _frames(right)
        receive(channel, bytearray.fromhex("f2f20e02dd04007e"))
        return False

    with patch.object(controller, "_pause", side_effect=finish_delay), raises_key(
        "option_unavailable", ServiceValidationError,
    ):
        await hass.services.async_call(DOMAIN, "jiecang_wake", {
            "device_id": [_device(hass, first), _device(hass, second)], "preset": "yoga",
        }, blocking=True)
    assert not _frames(left) and not _frames(right)


@pytest.mark.parametrize(("service", "fields", "reply"), [
    ("goto_preset", {"preset": 2}, "f2f20e024104007e"),
    ("save_preset", {"preset": 2, "confirmed": True}, "f2f20e024104007e"),
    ("timed_move", {"motor": "both", "direction": "up", "duration_ms": 200}, "f2f20f024300007e"),
])
async def test_batch_checks_the_reconnected_receivers_memory_or_layout(
    hass, dreamask_ble, mock_establish_connection, mock_coordinator_connected,
    enable_custom_integrations, service, fields, reply,
):
    first, left, second, right, receive = await _setup_two_dreamask_beds(
        hass, dreamask_ble, mock_establish_connection,
    )
    runtime = entry_runtime(hass, second.entry_id)
    right.disconnect.side_effect = lambda: setattr(right, "is_connected", False)
    assert await runtime.async_disconnect()
    old_write = right.write_gatt_char.side_effect

    async def write(role, frame, *, response):
        if service == "timed_move" and frame.hex() == "f1f1000140417e":
            receive(reply)
            receive("f2f2110109007e")
        elif service != "timed_move" and frame.hex() == "f1f100024000427e":
            receive(reply)
        else:
            await old_write(role, frame, response=response)

    async def connect(*_args, **_kwargs):
        right.is_connected = True
        return right

    right.write_gatt_char.side_effect = write
    mock_establish_connection.side_effect = connect
    key = "invalid_motor_for_bed_type" if service == "timed_move" else "invalid_preset_number"
    with raises_key(key, ServiceValidationError):
        await hass.services.async_call(DOMAIN, service, {
            "device_id": [_device(hass, first), _device(hass, second)], **fields,
        }, blocking=True)
    assert not _frames(left)
    assert all(frame.startswith("f1f100") for frame in _frames(right))


async def test_sequential_pair_refuses_both_alarms_before_opening_links(
    hass, dreamask_ble, mock_coordinator_connected, mock_establish_connection,
    mock_async_ble_device_from_address, enable_custom_integrations,
):
    parent, left_device, left, right = await _setup_dreamask_pair(
        hass, dreamask_ble, mock_establish_connection, mock_async_ble_device_from_address,
        right_layout="standard_2", mode=PAIR_CONNECTION_MODE_SEQUENTIAL,
    )
    mock_establish_connection.reset_mock()
    alarm = {"enabled": True, "time": "06:30:00", "wake_action": "memory_2"}
    with raises_key("live_capabilities_sequential", ServiceValidationError):
        await hass.services.async_call(DOMAIN, "set_alarm", {"device_id": parent, **alarm}, blocking=True)
    mock_establish_connection.assert_not_awaited()
    assert not _frames(left) and not _frames(right)

    await hass.services.async_call(DOMAIN, "set_alarm", {"device_id": left_device, **alarm}, blocking=True)
    assert [frame for frame in _frames(left) if frame[4:6] != "00"] == ["f1f15108010000061e040000827e"]
    assert not _frames(right)


async def test_leased_move_cannot_write_to_a_restarted_notification_session(
    hass, dreamask_ble, mock_coordinator_connected, enable_custom_integrations,
):
    entry, client, _ = dreamask_ble(hass, roles=(_G2,), layout="standard_2")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    controller = entry_runtime(hass, entry.entry_id).controller
    assert isinstance(controller, DreamaskController)
    original = controller.command_capability_session

    async def restart_notifications(_role, _frame, *, response):
        if len(_frames(client)) == 1:
            await controller.stop_notify()
            await controller.start_notify()
            assert controller.command_capability_session is not original

    client.write_gatt_char.side_effect = restart_notifications
    with patch.object(controller, "_pause", new=JiecangProfileController._pause), pytest.raises(BedNotConnectedError):
        await hass.services.async_call(DOMAIN, "timed_move", {
            "device_id": _device(hass, entry), "motor": "back", "direction": "up",
            "duration_ms": 250, "hold_owner": "card", "hold_generation": 1,
        }, blocking=True)
    assert _frames(client) == [_BACK[0]]


async def test_delayed_software_applies_early_alarm_and_massage_feedback(
    hass, dreamask_ble, mock_coordinator_connected, enable_custom_integrations,
):
    entry, client, receive = dreamask_ble(hass, software=None)
    started = client.start_notify.side_effect
    old_write = client.write_gatt_char.side_effect
    software_queries = 0

    async def subscribe(*args):
        await started(*args)
        receive("123406000400020040")

    async def write(role, frame, *, response):
        nonlocal software_queries
        if frame.hex() == "f1f100024000427e":
            software_queries += 1
            if software_queries == 3:
                receive(_SOFTWARE)
        await old_write(role, frame, response=response)

    client.start_notify.side_effect = subscribe
    client.write_gatt_char.side_effect = write
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    alarm = hass.states.get(_entity(hass, "sensor", "dreamask_alarm_time"))
    intensity = _entity(hass, "number", "massage_head_intensity")
    assert alarm.attributes["alarm_wake_action"] == "yoga"
    assert float(hass.states.get(intensity).state) == 3

    async def still_level_three(_role, _frame, *, response):
        receive("123406000400020040")

    client.write_gatt_char.side_effect = still_level_three
    await hass.services.async_call("number", "set_value", {"entity_id": intensity, "value": 2}, blocking=True)
    assert float(hass.states.get(intensity).state) == 3


async def test_rgb_write_is_refused_after_the_query_removes_rgb_support(
    hass, dreamask_ble, mock_coordinator_connected, enable_custom_integrations,
):
    entry, client, receive = dreamask_ble(hass, rgb=None)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    client.write_gatt_char.reset_mock()

    async def write(_role, frame, *, response):
        if frame.hex() == "f1f100020100037e":
            receive("f2f20e02db04007e")
            receive("f2f2520733221164012c01517e")

    client.write_gatt_char.side_effect = write
    with raises_key("option_unavailable", ServiceValidationError):
        await hass.services.async_call("light", "turn_on", {
            "entity_id": _entity(hass, "light", "under_bed_lights"), "rgb_color": [1, 2, 3],
        }, blocking=True)
    assert _frames(client) == ["f1f100020100037e"] * 2
