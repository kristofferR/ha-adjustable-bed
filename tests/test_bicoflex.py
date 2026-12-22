"""BicoFlex frozen vectors and public Home Assistant control paths."""

from __future__ import annotations

import asyncio
from contextlib import ExitStack
from unittest.mock import MagicMock, Mock

import pytest
from homeassistant.components.bluetooth import BluetoothServiceInfoBleak
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError

from custom_components.adjustable_bed import button, const, cover
from custom_components.adjustable_bed.beds.okin_gateway_apps import select_roles
from custom_components.adjustable_bed.codec import okin_nframe as codec
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.profiles import okin_gateway_apps as app
from scripts import wire_inputs
from scripts.wire_snapshot import FakeClock, FakeServices, virtual_time
from tests.test_okin_family_flow import ADDRESS, entry_for, finish_check
from tests.test_okin_gateway_apps import load_receiver, overlapping_holds, runs, session
from tests.test_okin_gateway_apps import make_client as make_gateway_client
from tests.test_vibradorm_family_flow import bluetooth_patches

BED_TYPE = const.BED_TYPE_BICOFLEX
LAYOUTS = wire_inputs.layouts()

# A103 command literals in app control order, followed by the neutral mask.
FRAMES = {
    "p1": (
        "e5fe160000000105", "e5fe160000000204", "e5fe160000000402", "e5fe1600000008fe",
        "e5fe1600000010f6", "e5fe1600000020e6", "e5fe1600000040c6", "e5fe160000008086",
        "e5fe1600000055b1", "e5fe16000000aa5c",
        "e5fe1600001000f6", "e5fe1600002000e6", "e5fe1600004000c6", "e5fe160000800086",
        "e5fe160001000005", "e5fe160002000004", "e5fe160000000006",
    ),
    "p2": (
        "040200000001", "040200000002", "040200000004", "040200000008",
        "040200000010", "040200000020", "040200000040", "040200000080",
        "040200000055", "0402000000aa",
        "040200001000", "040200002000", "040200004000", "040200008000",
        "040200010000", "040200020000", "040200000000",
    ),
}


def make_client(route):
    client = make_gateway_client()
    client.services = FakeServices(LAYOUTS[f"bicoflex:{route}"])
    client.read_gatt_char.return_value = bytes.fromhex("4578616d706c65")
    return client


@pytest.mark.parametrize("route", FRAMES)
def test_frozen_command_vectors(route):
    encode = codec.frame if route == "p2" else codec.gateway_frame
    profile = app.BICOFLEX
    for layout in profile.layouts.values():
        masks = [
            *(mask for keys in profile.motion_keys.values() for mask in keys),
            *layout.combined, *profile.memory_keys, app.BICOFLEX_SAVE, app.BICOFLEX_POCKET_LIGHT, 0,
        ]
        assert tuple(encode(mask).hex() for mask in masks) == FRAMES[route]
    assert codec.SETTINGS_INIT == b"\x01\x02"
    assert encode((0x01 | 0x04) & ~0x01).hex() == FRAMES[route][2]


@pytest.mark.parametrize(("plain", "value", "before", "after", "status"), [
    (False, "e3fe061000", 0, 0x1000, None),
    (False, "e3fe071000", 0x3000, 0x2000, None),
    (False, "e3fe082000", 0x3000, 0x1000, None),
    (False, "e5fe0b70003000", 0, 0x3000, None),
    (False, "e6fe0b7000500088", 0, 0x5000, 0x88),
    (True, "02068000", 0, 0x8000, None),
    (True, "02092000", 0x3000, 0x1000, None),
    (True, "0608000000001000", 0x2000, 0x2000, None),
    (True, "020a0000", 0x1000, 0x1000, None),
    (True, "050b7000500080", 0, 0x5000, 0x80),
])
def test_frozen_feedback_vectors(plain, value, before, after, status):
    data = bytes.fromhex(value)
    assert codec.parse_bicoflex_feedback(data, before, plain=plain) == (after, status)
    assert codec.parse_bicoflex_feedback(data[:-1], before, plain=plain) is None


@pytest.mark.parametrize("failure", ["peer", "parent", "write", "notify", "cccd", "duplicate selector", "aux mode"])
def test_role_admission_rejects_ambiguous_routes(failure):
    client = make_client("p2")
    table = client.services
    control = table.get_service(codec.SERVICE_UUID)
    write = table.get_characteristic(codec.WRITE_UUID)
    notify = table.get_characteristic(codec.STATUS_UUID)
    if failure == "peer":
        client.address = "AA:BB:CC:00:11:22"
    elif failure == "parent":
        write.service_handle += 1
    elif failure == "write":
        write.properties.append("write")
    elif failure == "notify":
        notify.properties[:] = ["indicate"]
    elif failure == "cccd":
        notify.descriptors.clear()
    elif failure == "duplicate selector":
        control.characteristics.append(table.get_characteristic(codec.REVISION_SELECTOR_UUID))
    elif failure == "aux mode":
        table.get_characteristic(codec.SETTINGS_WRITE_UUID).properties.append("write-without-response")
    with pytest.raises(BedNotConnectedError):
        select_roles(client, ADDRESS, app.BICOFLEX)
    client.write_gatt_char.assert_not_called()


def test_shared_okin_signals_do_not_suggest_bicoflex():
    info = MagicMock(spec=BluetoothServiceInfoBleak)
    info.name = "OKIN-123456"
    info.address = ADDRESS
    info.service_uuids = [codec.SERVICE_UUID]
    info.service_data = info.manufacturer_data = {}
    detected = detect_bed_type_detailed(info)
    assert detected.bed_type != BED_TYPE
    assert BED_TYPE not in (detected.ambiguous_types or ())


@pytest.mark.parametrize("valid", [True, False])
async def test_setup_requires_owner_confirmation_and_read_only_role_check(hass, enable_custom_integrations, valid):
    client = make_client("p2")
    if not valid:
        client.services.get_characteristic(codec.WRITE_UUID).properties.append("write")
    manager = hass.config_entries.flow
    with ExitStack() as stack:
        connect = bluetooth_patches(stack, client)
        result = await manager.async_init(const.DOMAIN, context={"source": "user"})
        flow = result["flow_id"]
        for data in (
            {CONF_ADDRESS: "select_by_app"},
            {const.CONF_BED_TYPE: app.BICOFLEX.name},
            {CONF_ADDRESS: ADDRESS},
            {const.CONF_PROTOCOL_VARIANT: "63360"},
            {CONF_NAME: "Bed"},
        ):
            result = await manager.async_configure(flow, data)
        assert result["step_id"] == "okin_gateway_confirm"
        assert result["description_placeholders"]["layout"] == "Layout 1 (4M) 63360"
        connect.assert_not_called()
        result = await finish_check(hass, await manager.async_configure(flow, {"confirm": True}))
        assert result["step_id"] == "verify_connection"
        assert connect.await_args.kwargs["use_services_cache"] is False
        client.write_gatt_char.assert_not_called()
        client.read_gatt_char.assert_not_called()
        client.start_notify.assert_not_called()
        if valid:
            result = await manager.async_configure(flow, {})
            assert result["type"] == FlowResultType.CREATE_ENTRY
            assert result["data"][const.CONF_OKIN_GATEWAY_RECEIVER] == app.receiver_confirmation(BED_TYPE, "63360", ADDRESS)
        else:
            assert set(result["data_schema"].schema["action"].config["options"]) == {"retry", "change_app"}
            manager.async_abort(flow)


@pytest.mark.parametrize(("route", "layout"), [("p1", "layout1"), ("p2", "layout2")])
async def test_public_controls_and_session_order(hass, route, layout):
    entry = entry_for(hass, {
        const.CONF_BED_TYPE: BED_TYPE,
        const.CONF_PROTOCOL_VARIANT: layout,
        const.CONF_OKIN_GATEWAY_RECEIVER: app.receiver_confirmation(BED_TYPE, layout, ADDRESS),
        const.CONF_CONNECTION_MODE: "always",
    })
    coordinator = AdjustableBedCoordinator(hass, entry)
    client = make_client(route)
    coordinator._client = client
    coordinator._link_ready = True
    controller = await create_controller(coordinator, BED_TYPE, layout, client)
    coordinator._controller = controller
    hass.data.setdefault(const.DOMAIN, {})[entry.entry_id] = coordinator

    operations = Mock()
    for method in ("read_gatt_char", "start_notify", "write_gatt_char"):
        operations.attach_mock(getattr(client, method), method)

    try:
        await controller.async_on_connect(session(client))
        ops = [(call[0], call.args[0].uuid) for call in operations.mock_calls]
        control_subscribe = ("start_notify", codec.STATUS_UUID)
        model = tuple(app.INFO_ROLES)[1]
        if route == "p2":
            assert ops == [
                ("start_notify", codec.SETTINGS_NOTIFY_UUID),
                ("write_gatt_char", codec.SETTINGS_WRITE_UUID),
                control_subscribe, ("read_gatt_char", model), ("read_gatt_char", model),
            ]
            assert client.write_gatt_char.await_args.args[1] == b"\x01\x02"
            assert client.write_gatt_char.await_args.kwargs == {"response": True}
            aux, notify = client.start_notify.await_args_list[0].args
            notify(aux, bytearray.fromhex("0103d8"))
            assert controller.protocol_diagnostics["receiver_range_raw"] == -40
        else:
            manufacturer = next(iter(app.INFO_ROLES))
            assert ops == [control_subscribe, *([("read_gatt_char", manufacturer)] * 2), ("read_gatt_char", model)]
        control, notify = client.start_notify.await_args.args
        notify(control, bytearray.fromhex("e6fe0b7000500088" if route == "p1" else "050b7000500080"))
        assert controller.protocol_diagnostics["app_indicators"] == {
            "memory_1": True, "memory_2": False, "memory_3": True, "memory_4": False,
        }
        assert controller.protocol_diagnostics["device_information"]["model"] == "Example"

        buttons, covers = [], []
        await button.async_setup_entry(hass, entry, buttons.extend)
        await cover.async_setup_entry(hass, entry, covers.extend)
        by_key = {entity._spec.key: entity for entity in buttons if isinstance(entity, button.ControllerActionButton)}
        assert {"memory_save_key", "pocket_light"} <= by_key.keys()
        assert not controller.supports_memory_programming
        assert not controller.supports_lights
        assert not controller.supports_light_toggle_control
        assert not any(key.startswith("program_memory_") for key in by_key)
        assert set(controller.held_control_options) >= {"combined_up", "combined_down", "memory_4"}
        assert ("head_up" in controller.held_control_options) is (route == "p1")
        for entity in (*buttons, *covers):
            entity.hass = hass

        save, light = (by_key[key] for key in ("memory_save_key", "pocket_light"))
        combined = next(entity for entity in covers if entity.entity_description.key == "combined")
        combined.async_write_ha_state = Mock()
        memory = next(
            entity for entity in buttons if isinstance(entity, button.AdjustableBedButton)
            and entity.entity_description.key == "preset_memory_4"
        )
        frames = tuple(map(bytes.fromhex, FRAMES[route]))
        client.write_gatt_char.reset_mock()
        with pytest.raises(ServiceValidationError):
            await save.async_press()
        client.write_gatt_char.assert_not_called()
        with virtual_time(FakeClock()):
            for press, first, count in (
                (combined.async_open_cover, frames[8], coordinator.motor_pulse_count),
                (memory.async_press, frames[13], 12),
                (lambda: save.async_press_confirmed(True), frames[14], 1),
                (light.async_press, frames[15], 1),
            ):
                await press()
                tx = client.services.get_characteristic(codec.WRITE_UUID)
                calls = client.write_gatt_char.await_args_list
                assert [call.args[1] for call in calls] == [first] * count + [frames[-1]] * 12
                assert all(call.args[0] is tx and call.kwargs == {"response": route == "p1"} for call in calls)
                client.write_gatt_char.reset_mock()

            first_submitted = asyncio.Event()

            async def write(*_args, **_kwargs):
                first_submitted.set()

            client.write_gatt_char.side_effect = write
            task = asyncio.create_task(combined.async_open_cover())
            await first_submitted.wait()
            await combined.async_stop_cover()
            await task
            assert [call.args[1] for call in client.write_gatt_char.await_args_list] == [frames[8]] + [frames[-1]] * 12

            client.write_gatt_char.reset_mock()
            first_submitted.clear()
            task = asyncio.create_task(combined.async_open_cover())
            await first_submitted.wait()
            old_table = client.services
            client.services = FakeServices(LAYOUTS[f"bicoflex:{route}"])
            with pytest.raises(BedNotConnectedError):
                await task
            assert client.write_gatt_char.await_count == 1
            assert client.write_gatt_char.await_args.args[0] is old_table.get_characteristic(codec.WRITE_UUID)
            assert controller.protocol_diagnostics == {}
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize(("route", "chord"), [
    ("p1", "e5fe160000000501"), ("p2", "040200000005"),
])
async def test_buttons_held_together_share_one_frame(hass, route, chord):
    client = make_client(route)
    coordinator, device_id = await load_receiver(hass, BED_TYPE, "layout2", client)
    try:
        sent = runs(await overlapping_holds(hass, client, device_id, "legs_up"))
    finally:
        await coordinator.async_shutdown()
    frames = tuple(map(bytes.fromhex, FRAMES[route]))
    assert [frame for frame, _ in sent] == [frames[0], bytes.fromhex(chord), frames[2], frames[-1]]
    assert sent[-1] == (frames[-1], 12)


@pytest.mark.parametrize("route", ["p1", "p2"])
async def test_rename_uses_the_receivers_name_role(hass, route):
    layout = dict(LAYOUTS[f"bicoflex:{route}"])
    if route == "p1":
        # Without the settings service the name goes to the plain name service.
        layout["services"] = {**layout["services"], app.NAME_SERVICE: [app.NAME_WRITE]}
        layout["properties"] = {**layout["properties"], app.NAME_WRITE: ["write"]}
    client = make_gateway_client()
    client.services = FakeServices(layout)
    coordinator, device_id = await load_receiver(hass, BED_TYPE, "layout1", client)
    writer = client.services.get_characteristic(app.NAME_WRITE if route == "p1" else codec.SETTINGS_WRITE_UUID)

    async def rename(name):
        client.write_gatt_char.reset_mock()
        await hass.services.async_call(
            const.DOMAIN, "rename", {"device_id": device_id, "name": name}, blocking=True,
        )
        return [(call.args, call.kwargs) for call in client.write_gatt_char.await_args_list]

    try:
        expected = b"Bett \xc3\xb8st" if route == "p1" else b"\x09\x04Bett \xc3\xb8st"
        assert await rename("Bett øst") == [((writer, expected), {"response": True})]
        limit = 20 if route == "p1" else 18
        assert (await rename("x" * limit))[0][0][1].endswith(b"x" * limit)
        for name in ("", "x" * (limit + 1), "ø" * (limit // 2) + "x"):
            with pytest.raises(ServiceValidationError):
                await rename(name)
            client.write_gatt_char.assert_not_called()
    finally:
        await coordinator.async_shutdown()


async def test_rename_is_refused_without_a_name_role(hass):
    client = make_client("p1")
    coordinator, device_id = await load_receiver(hass, BED_TYPE, "layout1", client)
    try:
        with pytest.raises(ServiceValidationError):
            await hass.services.async_call(
                const.DOMAIN, "rename", {"device_id": device_id, "name": "Bett"}, blocking=True,
            )
        client.write_gatt_char.assert_not_called()
    finally:
        await coordinator.async_shutdown()
