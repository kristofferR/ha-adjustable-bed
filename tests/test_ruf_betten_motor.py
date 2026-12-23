"""RUF Betten Motor 1.2 frames, feedback, setup and controls on both wire formats."""

from __future__ import annotations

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
from custom_components.adjustable_bed.detection import (
    detect_bed_type_detailed,
    get_bed_type_options,
)
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.profiles import okin_gateway_apps as app
from scripts import wire_inputs
from scripts.wire_snapshot import FakeClock, FakeServices, virtual_time
from tests.test_okin_family_flow import ADDRESS, finish_check
from tests.test_okin_gateway_apps import load_receiver, overlapping_holds, runs
from tests.test_okin_gateway_apps import make_client as make_gateway_client
from tests.test_vibradorm_family_flow import bluetooth_patches

BED_TYPE = const.BED_TYPE_RUF_BETTEN_MOTOR
# Back up/down, legs up/down, both up/down, idle.
FRAMES = {
    "p1": (
        "e5fe160000000105", "e5fe160000000204", "e5fe160000000402", "e5fe1600000008fe",
        "e5fe1600000055b1", "e5fe16000000aa5c", "e5fe160000000006",
    ),
    "p2": (
        "040200000001", "040200000002", "040200000004", "040200000008",
        "040200000055", "0402000000aa", "040200000000",
    ),
}


def make_client(route):
    client = make_gateway_client()
    client.services = FakeServices(wire_inputs.layouts()[f"ruf_betten_motor:{route}"])
    client.read_gatt_char.return_value = b"Example"
    return client


# The report's parser cases, one receiver state after another.
@pytest.mark.parametrize(("plain", "steps"), [
    (False, [
        ("05fe0604000000", 0x04000000, None), ("05fe0704000000", 0, None),
        ("05fe0804000000", 0x04000000, None), ("05fe0904000000", 0, None),
    ]),
    (False, [("0afe0b04000001ff0000007f", 0x04000000, 0x7F)]),
    (True, [
        ("040604000000", 0x04000000, None), ("040704000000", 0, None),
        ("040804000000", 0x04000000, None), ("040904000000", 0, None),
    ]),
    (True, [("090b04000001ff0000007f", 0x04000000, 0x7F)]),
    (True, [("080b04000001ff000000", 0x04000000, None)]),
    (True, [("0608000004000000", 0, None)]),
])
def test_frozen_feedback_vectors(plain, steps):
    mask = 0
    for data, expected, status in steps:
        parsed = codec.parse_bicoflex_feedback(bytes.fromhex(data), mask, plain=plain)
        assert parsed == (expected, status)
        mask = expected
    if plain:
        assert codec.parse_bicoflex_feedback(bytes.fromhex("04060400"), 0, plain=True) is None


def test_writers_with_both_modes_follow_the_android_default():
    client = make_client("p2")
    for uuid in (codec.WRITE_UUID, codec.SETTINGS_WRITE_UUID):
        client.services.get_characteristic(uuid).properties[:] = ["write", "write-without-response"]
    roles = select_roles(client, ADDRESS, app.RUF_BETTEN_MOTOR)
    assert roles.response is False
    assert roles.auxiliary is not None and roles.auxiliary.response is False
    with pytest.raises(BedNotConnectedError):
        select_roles(client, ADDRESS, app.BICOFLEX)


def test_shared_okin_signals_do_not_suggest_the_app():
    info = MagicMock(spec=BluetoothServiceInfoBleak)
    info.name, info.address = "OKIN-123456", ADDRESS
    info.service_uuids = [codec.SERVICE_UUID]
    info.service_data = info.manufacturer_data = {}
    detected = detect_bed_type_detailed(info)
    assert BED_TYPE not in (detected.bed_type, *(detected.ambiguous_types or ()))


@pytest.mark.parametrize("route", FRAMES)
async def test_setup_by_app_name_asks_no_layout(hass, enable_custom_integrations, route):
    label = {row["value"]: row["label"] for row in get_bed_type_options()}[BED_TYPE]
    assert "RUF Betten Motor" in label
    client = make_client(route)
    manager = hass.config_entries.flow
    with ExitStack() as stack:
        bluetooth_patches(stack, client)
        result = await manager.async_init(const.DOMAIN, context={"source": "user"})
        flow = result["flow_id"]
        for data in (
            {CONF_ADDRESS: "select_by_app"},
            {const.CONF_BED_TYPE: label},
            {CONF_ADDRESS: ADDRESS},
            {CONF_NAME: "Bed"},
        ):
            result = await manager.async_configure(flow, data)
        assert result["step_id"] == "okin_gateway_confirm"
        assert result["description_placeholders"]["layout"] == "Back and legs"
        result = await finish_check(hass, await manager.async_configure(flow, {"confirm": True}))
        assert result["step_id"] == "verify_connection"
        client.write_gatt_char.assert_not_called()
        result = await manager.async_configure(flow, {})
    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["data"][const.CONF_OKIN_GATEWAY_RECEIVER] == app.receiver_confirmation(
        BED_TYPE, "standard", ADDRESS
    )
    assert result["data"][const.CONF_MOTOR_COUNT] == 2


@pytest.mark.parametrize("route", FRAMES)
async def test_the_receiver_table_picks_the_format_of_every_control(hass, route):
    client = make_client(route)
    coordinator, _device = await load_receiver(hass, BED_TYPE, "standard", client)
    controller = coordinator.controller
    try:
        writes = [call.args[1] for call in client.write_gatt_char.await_args_list]
        subscribed = [call.args[0].uuid for call in client.start_notify.await_args_list]
        # Only a receiver with the settings service is asked for its range.
        if route == "p2":
            assert (writes, subscribed) == ([b"\x01\x02"], [codec.SETTINGS_NOTIFY_UUID, codec.STATUS_UUID])
            aux, notify = client.start_notify.await_args_list[0].args
            notify(aux, bytearray.fromhex("0103c4"))
            assert controller.protocol_diagnostics["receiver_range_raw"] == -60
        else:
            assert (writes, subscribed) == ([], [codec.STATUS_UUID])
        control, notify = client.start_notify.await_args.args
        notify(control, bytearray.fromhex("05fe0604000000" if route == "p1" else "040604000000"))
        assert controller.protocol_diagnostics["receiver_state_raw"] == 0x04000000

        buttons, covers = [], []
        await button.async_setup_entry(hass, coordinator.entry, buttons.extend)
        await cover.async_setup_entry(hass, coordinator.entry, covers.extend)
        # The app has movement keys only: no memory, save key or light.
        keys = {entity.unique_id.removeprefix(f"{ADDRESS}_") for entity in buttons}
        assert not any("memory" in key or "light" in key or key.startswith("preset") for key in keys)
        assert [entity.entity_description.key for entity in covers] == ["back", "legs", "combined"]
        *moves, idle = map(bytes.fromhex, FRAMES[route])
        with virtual_time(FakeClock()):
            for index, entity in enumerate(covers):
                entity.hass, entity.async_write_ha_state = hass, Mock()
                for press, frame in (
                    (entity.async_open_cover, moves[2 * index]),
                    (entity.async_close_cover, moves[2 * index + 1]),
                ):
                    client.write_gatt_char.reset_mock()
                    await press()
                    # One idle write at release and ten more from the 90 ms timer.
                    assert [call.args[1] for call in client.write_gatt_char.await_args_list] == [
                        *[frame] * coordinator.motor_pulse_count, *[idle] * 11,
                    ]
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize(("route", "second", "chord"), [
    ("p1", "legs_up", "e5fe160000000501"), ("p1", "legs_down", "e5fe1600000009fd"),
    ("p2", "legs_up", "040200000005"), ("p2", "legs_down", "040200000009"),
])
async def test_buttons_held_together_share_one_frame(hass, route, second, chord):
    client = make_client(route)
    coordinator, device_id = await load_receiver(hass, BED_TYPE, "standard", client)
    try:
        sent = runs(await overlapping_holds(hass, client, device_id, second))
    finally:
        await coordinator.async_shutdown()
    up, _down, legs_up, legs_down, *_both, idle = map(bytes.fromhex, FRAMES[route])
    alone = legs_up if second == "legs_up" else legs_down
    assert [frame for frame, _ in sent] == [up, bytes.fromhex(chord), alone, idle]
    assert sent[-1] == (idle, 11)


@pytest.mark.parametrize(("route", "frame", "limit"), [
    ("p1", "42c3a47474", 20), ("p2", "050442c3a47474", 18),
])
async def test_rename_uses_the_receivers_name_role(hass, route, frame, limit):
    client = make_client(route)
    coordinator, device_id = await load_receiver(hass, BED_TYPE, "standard", client)

    async def rename(name):
        client.write_gatt_char.reset_mock()
        await hass.services.async_call(
            const.DOMAIN, "rename", {"device_id": device_id, "name": name}, blocking=True,
        )

    try:
        await rename("Bätt")
        ((writer, data), _kwargs) = client.write_gatt_char.await_args
        assert writer.uuid == (app.NAME_WRITE if route == "p1" else codec.SETTINGS_WRITE_UUID)
        assert data.hex() == frame
        with pytest.raises(ServiceValidationError):
            await rename("x" * (limit + 1))
        client.write_gatt_char.assert_not_called()
    finally:
        await coordinator.async_shutdown()
