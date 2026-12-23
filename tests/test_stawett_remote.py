"""stawett Remote and PM Control setup changes and receiver-gated controls."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.exceptions import ServiceValidationError

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.beds.fsm_relax.caresse import StawettRemoteController
from custom_components.adjustable_bed.config_flow import AdjustableBedOptionsFlow
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from scripts.wire_beds.limoss import dd_frame, decode_dd
from tests.hold_lease_wire import virtual_clock
from tests.test_coordinator_limoss_remote import actual_coordinator


@pytest.mark.parametrize(
    ("name", "raw", "offered"),
    [("bed limoss", b"", True), ("LIMOSS", b"", False), ("bed", b"limoss", False),
     ("bed", b"\x02limoss", True), (None, b"\x02limoss", False)],
)
def test_stawett_discovery_offers_an_explicit_choice(name, raw, offered):
    info = SimpleNamespace(
        name=name, address="AA:BB:CC:DD:EE:FF", service_uuids=[const.LIMOSS_SERVICE_UUID],
        manufacturer_data={}, service_data={}, advertisement=SimpleNamespace(raw=raw),
    )
    result = detect_bed_type_detailed(info)
    assert result.bed_type != const.BED_TYPE_STAWETT_REMOTE
    assert (const.BED_TYPE_STAWETT_REMOTE in (result.ambiguous_types or ())) == offered


async def _keyboard(hass, **settings):
    coordinator = actual_coordinator(
        hass, bed_type=const.BED_TYPE_STAWETT_REMOTE,
        **{"has_light": True, "has_massage": True, "reverse_motor_4": True, **settings},
    )
    controller = await create_controller(
        coordinator, const.BED_TYPE_STAWETT_REMOTE, None, coordinator.client
    )
    assert isinstance(controller, StawettRemoteController)
    coordinator._controller = controller
    await controller.start_notify()
    return coordinator, controller, coordinator.client.start_notify.await_args.args[1]


@pytest.mark.parametrize("fail", [False, True])
async def test_disabled_features_finish_before_configure_saves(hass, fail):
    coordinator, controller, receive = await _keyboard(hass)
    coordinator.remember_limoss_keyboard_capabilities(bytes.fromhex("0202000000"))
    fresh = bytes.fromhex("0204000001")
    reconnected = {
        **coordinator.entry.data,
        "capabilities": {const.BED_TYPE_STAWETT_REMOTE: fresh.hex()},
    }
    sent = []

    async def write(_char, packet, *, response):
        assert response is False
        assert coordinator.entry.data == reconnected
        sent.append(decode_dd(packet)[0].hex())
        if fail:
            raise ConnectionError("lost link")

    async def execute(command, *, cancel_running):
        assert cancel_running
        # Reconnecting for the OFF commands learns a new layout before the first write.
        receive(None, bytearray(dd_frame(fresh, 1)))
        coordinator.remember_limoss_keyboard_capabilities(fresh)
        with virtual_clock():
            await command(controller)

    coordinator.client.write_gatt_char.side_effect = write
    coordinator.async_execute_controller_command = AsyncMock(side_effect=execute)
    flow = AdjustableBedOptionsFlow(coordinator.entry)
    flow.hass = hass
    flow.handler = coordinator.entry.entry_id
    result = await flow.async_step_settings(
        {const.CONF_HAS_LIGHT: False, const.CONF_HAS_MASSAGE: False}
    )
    assert coordinator.entry.data["capabilities"] == reconnected["capabilities"]
    if fail:
        assert result["errors"] == {"base": "limoss_remote_feature_update_failed"}
        assert coordinator.entry.data == reconnected
        assert sent == ["7100000000"]
    else:
        assert result["type"] == "create_entry"
        assert sent == ["7100000000"] * 10 + ["6600000000"] * 10
        assert not coordinator.entry.data[const.CONF_HAS_LIGHT]
        assert not coordinator.entry.data[const.CONF_HAS_MASSAGE]


async def test_split_capability_and_unsolicited_serial_gate_the_right_entities(hass):
    coordinator, controller, receive = await _keyboard(hass)
    assert not controller.controller_button_specs
    counts = bytearray(dd_frame(bytes.fromhex("0202000000"), 2))
    counts[-1] ^= 1  # The app consumes a complete DD record even with a bad checksum.
    receive(None, b"noise" + counts[:6])
    assert not controller.controller_button_specs
    receive(None, counts[6:] + dd_frame(bytes.fromhex("0680000001"), 3))
    assert controller.held_control_options == (
        "bed_up", "bed_down", "both_massage_up", "both_massage_down", "under_bed_light",
    )
    assert controller.persisted_app_state["serial"] == -2147483647
    assert not controller.supports_memory_programming
    assert not any(spec.requires_confirmation for spec in controller.controller_button_specs)
    with pytest.raises(ServiceValidationError):
        await controller.calibrate(confirmed=True)
    coordinator.client.write_gatt_char.assert_not_awaited()
    receive(None, bytearray(dd_frame(bytes.fromhex("0204000100"), 4)))
    assert controller.memory_slot_count == 8
    assert controller.protocol_diagnostics["fsm_relax_reported_memory_count"] == 256
    calibration = next(s for s in controller.controller_button_specs if s.key == "stawett_calibrate")
    assert calibration.enforce_confirmation and calibration.hold is None
    await controller.calibrate(confirmed=True)
    with pytest.raises(ServiceValidationError):
        await controller.calibrate(confirmed=True)
    receive(None, bytearray(dd_frame(bytes.fromhex("0500000000"), 5)))
    await controller.calibrate(confirmed=True)
    assert [decode_dd(c.args[1])[0].hex() for c in coordinator.client.write_gatt_char.await_args_list] == [
        "0500000001", "0500000001",
    ]


# PM Control 1.4's chair pictures: the first motor moves the back, not the footrest.
_PM_CONTROL_CHAIR = {
    0x12: ("chair_back_down", "Recline chair back"),
    0x13: ("chair_back_up", "Raise chair back"),
    0x22: ("footrest_up", "Footrest up"),
    0x23: ("footrest_down", "Footrest down"),
    0x50: ("recline", "Recline chair"),
    0x51: ("upright", "Sit upright"),
    0x32: ("stand_up_lift_up", "Raise stand-up lift"),
    0x33: ("stand_up_lift_down", "Lower stand-up lift"),
}


@pytest.mark.parametrize(("keys", "opcodes"), [
    (2, [0x50, 0x51]),
    (4, [0x12, 0x13, 0x22, 0x23, 0x50, 0x51]),
    (6, list(_PM_CONTROL_CHAIR)),
    (8, list(_PM_CONTROL_CHAIR)),
])
async def test_pm_control_chair_buttons_move_the_part_they_name(hass, keys, opcodes):
    coordinator, controller, receive = await _keyboard(
        hass, **{const.CONF_PRODUCT_TYPE: "pm_control_chair"}
    )
    receive(None, bytearray(dd_frame(bytes((2, keys, 0, 0, 1)), 1)))
    buttons = [spec for spec in controller.controller_button_specs if spec.hold is not None]
    named = [_PM_CONTROL_CHAIR[opcode] for opcode in opcodes]
    assert [
        (spec.key, spec.translation_placeholders["action"]) for spec in buttons
    ] == [(f"stawett_{key}", label) for key, label in named]
    for spec, opcode in zip(buttons, opcodes, strict=True):
        coordinator.client.write_gatt_char.reset_mock()
        with virtual_clock():
            await controller.hold_control(spec.hold.control, 60)
        sent = [decode_dd(c.args[1])[0].hex() for c in coordinator.client.write_gatt_char.await_args_list]
        assert sent == [f"{opcode:02x}00000001"] + ["8000000001"] * 5
