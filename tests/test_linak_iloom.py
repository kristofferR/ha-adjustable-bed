"""Frozen iloom bed control literals and runtime behavior."""

import asyncio
import json
from pathlib import Path

import pytest

from tests.hold_lease_wire import virtual_clock

VECTORS = json.loads((Path(__file__).parent / "fixtures/linak-iloom-vectors.json").read_text())


@pytest.mark.parametrize(
    ("vector_id", "inputs", "hex_value"),
    VECTORS,
)
async def test_frozen_transmit_vectors(vector_id, inputs, hex_value):
    controller, coordinator, _, _ = _controller()
    slots = {"tv": 1, "sleeping": 2, "reading": 3, "personal": 4}
    action, _, detail = vector_id.partition("-")
    index = 0
    with virtual_clock():
        if action == "name":
            await controller.rename_device(inputs["name"])
        elif action == "release":
            await controller.stop_all()
        elif action == "save":
            await controller.program_memory(slots[inputs["slot"].lower()])
            index = inputs["step"] - 1
        elif action == "light":
            await (controller.lights_on() if detail == "on" else controller.lights_off())
        elif action == "recall":
            await controller.recall_memory(slots[detail], hold_ms=100)
        else:
            axis = "legs" if action == "feet" else action
            await controller.hold_control(f"{axis}_{detail}", 100)
    assert coordinator.client.write_gatt_char.await_args_list[index].args[1] == bytes.fromhex(hex_value)


def _controller(properties=("write", "write-without-response")):
    """Return a live fixture with decoy characteristics on unrelated services."""
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock

    from custom_components.adjustable_bed.beds.linak.iloom import _GAP_SERVICE, IloomController
    from custom_components.adjustable_bed.const import (
        LINAK_CONTROL_CHAR_UUID,
        LINAK_CONTROL_SERVICE_UUID,
        LINAK_DEVICE_NAME_UUID,
    )

    writer = SimpleNamespace(uuid=LINAK_CONTROL_CHAR_UUID, properties=properties, handle=1)
    name = SimpleNamespace(uuid=LINAK_DEVICE_NAME_UUID, properties=["write"], handle=2)
    services = {
        LINAK_CONTROL_SERVICE_UUID: SimpleNamespace(get_characteristic={writer.uuid: writer}.get),
        _GAP_SERVICE: SimpleNamespace(get_characteristic={name.uuid: name}.get),
    }
    client = SimpleNamespace(
        is_connected=True, services=SimpleNamespace(get_service=services.get),
        write_gatt_char=AsyncMock(),
    )
    coordinator = Mock(client=client, motor_count=2, motor_pulse_count=2, connection_generation=1)
    coordinator.cancel_command = asyncio.Event()
    controller = IloomController(coordinator)
    coordinator.controller = controller
    return controller, coordinator, writer, name


@pytest.mark.parametrize("response", [False, True])
async def test_held_movement_refresh_and_single_byte_release(response):
    properties = ("write",) if response else ("write", "write-without-response")
    controller, coordinator, writer, _ = _controller(properties)
    client = coordinator.client
    event = coordinator.cancel_command
    seen = []
    with virtual_clock():
        loop = asyncio.get_running_loop()
        started = loop.time()

        async def write(characteristic, data, *, response):
            seen.append((characteristic, data, response, round(1000 * (loop.time() - started))))
            if len(seen) == 2:
                event.set()

        client.write_gatt_char.side_effect = write
        await controller.hold_control("all_down", 1000)
    assert seen == [(writer, bytes.fromhex(payload), response, when) for payload, when in (
        ("00 00", 100), ("00 00", 200), ("ff", 300),
    )]


@pytest.mark.parametrize(("slot", "final"), [(1, "0c"), (2, "0e"), (3, "0f"), (4, "44")])
async def test_save_finishes_selected_slot_on_the_original_link(slot, final):
    controller, coordinator, writer, _ = _controller()
    seen = []
    with virtual_clock():
        loop = asyncio.get_running_loop()
        started = loop.time()

        async def write(characteristic, data, *, response):
            seen.append((characteristic, data, response, round(1000 * (loop.time() - started))))
            if len(seen) == 2:
                coordinator.cancel_command.set()

        coordinator.client.write_gatt_char.side_effect = write
        await controller.program_memory(slot)
    assert seen == [(writer, bytes.fromhex(payload), False, when) for payload, when in (
        ("ff", 0), ("0d 00", 100), (f"{final} 00", 200),
    )]


async def test_name_uses_gap_and_is_redacted():
    controller, coordinator, _, name = _controller()
    await controller.rename_device("Bed 1-A")
    coordinator.client.write_gatt_char.assert_awaited_once_with(name, b"Bed 1-A", response=True)
    assert controller._format_command_trace_payload(b"Bed 1-A")["redacted"]
    for invalid in ("", " ", "É", "x" * 17, "Bed?"):
        with pytest.raises(ValueError):
            controller.validate_device_rename(invalid)


def test_manual_app_route_owns_axes_and_uses_platform_bonding():
    from custom_components.adjustable_bed import const
    from custom_components.adjustable_bed.detection import APP_VARIANT_CHOICES
    from custom_components.adjustable_bed.setup_questions import setup_profile_for

    data = {const.CONF_BED_TYPE: const.BED_TYPE_LINAK, const.CONF_PROTOCOL_VARIANT: "iloom"}
    profile = setup_profile_for(data)
    assert profile is not None and profile.settled(data)[const.CONF_MOTOR_COUNT] == 2
    assert const.requires_pairing(const.BED_TYPE_LINAK, "iloom")
    assert APP_VARIANT_CHOICES[(const.BED_TYPE_LINAK, "iloom")] == "iloom bed control app"
