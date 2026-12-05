"""Connection admission, entity controls and cancellation for the Softide remotes."""

import asyncio
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock, call

import pytest
from bleak.exc import BleakError

from custom_components.adjustable_bed.beds.softide_eebb import SoftideEeBbController
from custom_components.adjustable_bed.codec import softide_eebb as codec
from custom_components.adjustable_bed.const import (
    BED_TYPE_LUXURY_REMOTE,
    BED_TYPE_SOFTIDE_BLE_H,
    BED_TYPE_SOFTIDE_BLE_M,
    CONF_SOFTIDE_BED_SIDE,
)
from custom_components.adjustable_bed.detection import get_bed_type_options
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.profiles import softide_eebb as app
from custom_components.adjustable_bed.setup_questions import setup_profile
from custom_components.adjustable_bed.state_keys import MASSAGE_TIMER_MINUTES, massage_intensity
from tests.hold_lease_wire import virtual_clock

CLOCK = datetime(2026, 12, 2, 21, 34, 56)


def receiver(bed_type=BED_TYPE_SOFTIDE_BLE_H, *, properties=("write",), side="both"):
    info = SimpleNamespace(uuid=codec.INFO, handle=1)
    notify = SimpleNamespace(uuid=codec.NOTIFY, handle=2)
    second_notify = SimpleNamespace(uuid=codec.NOTIFY, handle=4)
    first_writer = SimpleNamespace(uuid=codec.WRITE, properties=["write"], handle=3)
    writer = SimpleNamespace(uuid=codec.WRITE, properties=properties, handle=5)
    client = MagicMock(
        services=[
            SimpleNamespace(characteristics=[info, notify, first_writer]),
            SimpleNamespace(characteristics=[second_notify, writer]),
        ],
        is_connected=True,
        write_gatt_char=AsyncMock(),
        start_notify=AsyncMock(),
        stop_notify=AsyncMock(),
    )
    coordinator = MagicMock(
        client=client,
        motor_count=2,
        motor_pulse_count=3,
        controller_state={},
        cancel_command=asyncio.Event(),
    )
    profile = app.PROFILES[bed_type]
    controller = SoftideEeBbController(
        coordinator, profile, profile.side({CONF_SOFTIDE_BED_SIDE: side})
    )
    session = MagicMock(
        client=client,
        is_current=Mock(return_value=True),
        async_start_notify=controller.start_notify,
    )
    return controller, coordinator, session


@pytest.mark.parametrize(
    ("properties", "response"),
    [
        (("write",), True),
        (("write-without-response",), False),
        (("write", "write-without-response"), False),
    ],
)
async def test_dynamic_gatt_roles_and_current_timer_feedback(monkeypatch, properties, response):
    controller, coordinator, session = receiver(properties=properties)
    client = session.client
    monkeypatch.setattr("homeassistant.util.dt.now", lambda: CLOCK)
    # Android's local subscription does not gate readiness.
    client.start_notify.side_effect = [BleakError("no notification channel"), None]
    await controller.async_on_connect(session)
    assert client.start_notify.await_count == 2
    client.write_gatt_char.assert_not_awaited()
    assert await controller.async_read_device_info(session)
    await controller.preset_flat()
    writer = client.services[1].characteristics[1]
    client.write_gatt_char.assert_awaited_once_with(
        writer, codec.control(3, 8, CLOCK), response=response
    )

    notify, receive = client.start_notify.call_args.args
    receive(notify, bytearray(bytes(14) + b"\x02\x00"))
    coordinator.handle_controller_state_updates.assert_called_once_with(MASSAGE_TIMER_MINUTES(20))
    coordinator.handle_controller_state_updates.reset_mock()
    receive(writer, bytearray(bytes(14) + b"\x02\x00"))
    receive(notify, bytearray(bytes(13) + b"\x20\x02\x00"))
    receive(notify, bytearray(8))
    session.is_current.return_value = False
    receive(notify, bytearray(bytes(14) + b"\x03\x00"))
    coordinator.handle_controller_state_updates.assert_not_called()


@pytest.mark.parametrize("missing", [codec.INFO, codec.NOTIFY, codec.WRITE])
async def test_fresh_session_requires_all_three_roles(missing):
    controller, _coordinator, session = receiver()
    client = session.client
    await controller.async_on_connect(session)
    controller.on_disconnect()
    for service in client.services:
        service.characteristics = [char for char in service.characteristics if char.uuid != missing]
    with pytest.raises(BedNotConnectedError):
        await controller.async_on_connect(session)
    with pytest.raises(BedNotConnectedError):
        await controller.preset_flat()
    client.write_gatt_char.assert_not_awaited()


async def test_hold_refreshes_timestamp_and_stops_without_a_write(monkeypatch):
    controller, coordinator, session = receiver()
    await controller.async_on_connect(session)
    client = session.client
    sampled = iter((CLOCK, CLOCK + timedelta(seconds=1)))
    monkeypatch.setattr("homeassistant.util.dt.now", lambda: next(sampled))
    tick_times = []

    async def record(*_args, **_kwargs):
        tick_times.append(asyncio.get_running_loop().time())
        if len(tick_times) == 2:
            coordinator.cancel_command.set()

    client.write_gatt_char.side_effect = record
    with virtual_clock():
        await controller.hold_control("tilt_down", 2000)
        await controller.stop_all()
    assert tick_times[1] - tick_times[0] == pytest.approx(0.190)
    writer = client.services[1].characteristics[1]
    assert client.write_gatt_char.await_args_list == [
        call(writer, codec.control(3, 0x72, CLOCK), response=True),
        call(writer, codec.control(3, 0x72, CLOCK + timedelta(seconds=1)), response=True),
    ]


@pytest.mark.parametrize(
    ("bed_type", "side", "axes", "wire_side", "rename"),
    [
        (BED_TYPE_LUXURY_REMOTE, "both", ("back", "legs", "lumbar", "tilt"), 1, False),
        (BED_TYPE_SOFTIDE_BLE_H, "right", ("back", "legs", "lumbar", "tilt"), 2, True),
        (BED_TYPE_SOFTIDE_BLE_M, "both", ("back", "legs"), 3, True),
    ],
)
async def test_manual_setup_and_control_shapes(
    monkeypatch, bed_type, side, axes, wire_side, rename
):
    controller, coordinator, session = receiver(bed_type, side=side)
    await controller.async_on_connect(session)
    monkeypatch.setattr("homeassistant.util.dt.now", lambda: CLOCK)
    profile = setup_profile(bed_type, None)
    assert profile is not None
    assert tuple(q.key for q in profile.questions) == ((CONF_SOFTIDE_BED_SIDE,) if rename else ())
    assert bed_type in {row["value"] for row in get_bed_type_options()}
    assert tuple(spec.key for spec in controller.motor_control_specs) == axes
    assert not controller.supports_single_address_pairing
    assert controller.supports_device_rename == rename

    coordinator.controller_state[massage_intensity("foot")] = 2
    await controller.massage_foot_up()
    coordinator.controller_state[massage_intensity("head")] = 7
    await controller.massage_head_up()
    await controller.set_massage_intensity("head", 0)
    await controller.set_massage_timer(20)
    await controller.massage_off()
    await controller.lights_on()
    await controller.lights_off()
    await controller.preset_lounge()
    assert [write.args[1] for write in session.client.write_gatt_char.await_args_list] == [
        codec.control(wire_side, key, CLOCK)
        for key in (0x5F, 0, 0x29, 0x14, 0x18, 0x75, 0x76, 0x06)
    ]
    if rename:
        from homeassistant.exceptions import ServiceValidationError

        with pytest.raises(ServiceValidationError):
            await controller.rename_device("é")
        await controller.rename_device(" Bed ")
        packet = session.client.write_gatt_char.await_args.args[1]
        assert packet == bytes.fromhex("ef0242656400000000000000000000000003")
        assert "hex" not in coordinator.record_command_trace.call_args.kwargs["payload"]
