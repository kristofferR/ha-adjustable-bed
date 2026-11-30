"""ErgoGuest A142 vectors, notification admission and scheduler behavior."""

import asyncio

import pytest
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.beds.keeson.ergoguest import ErgoGuestController
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.profiles import ergoguest as app
from tests.hold_lease_wire import _tool, virtual_clock

VECTORS = {
    "head_up": "aa03000a00040101000000f9f355",
    "head_down": "aa03000a00040102000000f8f355",
    "feet_up": "aa03000a00040104000000f6f355",
    "feet_down": "aa03000a00040108000000f2f355",
    "zero_g": "aa03000a00040100100000eaf355",
    "massage_timer": "aa03000a00040100020000f8f355",
    "massage_all": "aa03000a00040100010000f9f355",
    "massage_head_up": "aa03000a00040100080000f2f355",
    "massage_head_down": "aa03000a000401000080007af355",
    "massage_foot_up": "aa03000a00040100040000f6f355",
    "massage_foot_down": "aa03000a00040100000001f9f355",
    "massage_header": "aa03000a00040100080000f2f355",
    "massage_footer": "aa03000a00040100040000f6f355",
    "tv": "aa03000a00040100400000baf355",
    "anti_snore": "aa03000a000401008000007af355",
    "light": "aa03000a00040100000200f8f355",
    "flat": "aa03000a00040100000008f2f355",
    "inquiry": "aa03000a00040100000000faf355",
    "release": "aa03000a00040100000000faf355",
}


@pytest.mark.parametrize(("action", "literal"), VECTORS.items())
def test_frozen_key(action, literal):
    assert app.frame(action) == bytes.fromhex(literal)


@pytest.mark.parametrize(("length", "offset"), [(19, 15), (22, 16)])
@pytest.mark.parametrize(
    ("header", "level", "timer", "expected"),
    [
        (0xDD, 0x3F, 255, (-1, False)),
        (0xDD, 0x40, 1, (0, True)),
        (0xDD, 0x7F, 2, (1, True)),
        (0xDD, 0x80, 3, (2, False)),
        (0xDD, 0xFF, 0, (None, False)),
        (0x89, 0x40, 3, (2, None)),
    ],
)
def test_remote_fields(length, offset, header, level, timer, expected):
    packet = bytearray(length)
    packet[0], packet[offset - 1], packet[offset] = header, level, timer
    assert app.remote_fields(bytes(packet)) == expected
    assert app.remote_fields(bytes(packet) + b"\x00") == (None, None)


@pytest.fixture
async def bed(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations, request
):
    client = mock_bleak_client
    if getattr(request, "param", False):
        client.start_notify.side_effect = RuntimeError("CCCD failed at setup")
    write = const.NORDIC_UART_WRITE_CHAR_UUID
    notify = const.NORDIC_UART_READ_CHAR_UUID
    client.services = _tool().FakeServices(
        {
            "services": {const.NORDIC_UART_SERVICE_UUID: [write, notify]},
            "properties": {write: ["write-without-response"], notify: ["notify"]},
        }
    )
    address = "AA:BB:CC:DD:01:42"
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        unique_id=address,
        data={
            "address": address,
            "name": "ErgoGuest",
            const.CONF_BED_TYPE: const.BED_TYPE_ERGOGUEST,
            const.CONF_DISABLE_ANGLE_SENSING: True,
            const.CONF_CONNECTION_MODE: const.CONNECTION_MODE_IDLE,
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = hass.data[const.DOMAIN][entry.entry_id]
    assert isinstance(coordinator.controller, ErgoGuestController)
    return coordinator, client


@pytest.mark.parametrize(
    ("action", "ticks", "frames"),
    [
        ("head_up", (0, 100, 500), ("head_up", "head_up", "release")),
        ("zero_g", (0, 500), ("zero_g", "release")),
        ("flat", (0, 300, 500, 700), ("flat", "release", "release", "release")),
        ("inquiry", (300, 500, 700), ("release", "release", "release")),
    ],
)
async def test_action_schedule(bed, action, ticks, frames):
    coordinator, client = bed
    controller = coordinator.controller
    writes = []
    client.write_gatt_char.side_effect = lambda _, payload, **kw: writes.append(
        (asyncio.get_running_loop().time(), payload, kw["response"])
    )
    with virtual_clock():
        start = asyncio.get_running_loop().time()
        await coordinator.async_execute_controller_command(
            lambda c: c.run_action(action, duration_ms=200)
        )
    assert [(round((tick - start) * 1000), data, response) for tick, data, response in writes] == [
        (tick, bytes.fromhex(VECTORS[frame]), False)
        for tick, frame in zip(ticks, frames, strict=True)
    ]
    assert controller is coordinator.controller


async def test_subscription_failure_blocks_touch(bed):
    coordinator, client = bed
    controller = coordinator.controller
    await controller.stop_notify()
    client.start_notify.side_effect = RuntimeError("CCCD failed")
    with pytest.raises(RuntimeError, match="CCCD failed"):
        await controller.start_notify()
    with pytest.raises(BedNotConnectedError):
        await controller.preset_zero_g()
    client.write_gatt_char.assert_not_awaited()


async def test_cancelled_motor_releases_only_on_captured_link(bed):
    coordinator, client = bed
    controller = coordinator.controller
    cancel = coordinator.cancel_command

    async def disconnect(*_args, **_kwargs):
        cancel.set()
        controller.on_disconnect()
        await controller.async_discover_capabilities()
        await controller.start_notify()

    client.write_gatt_char.side_effect = disconnect
    with virtual_clock(), pytest.raises(asyncio.CancelledError):
        await controller.hold_control("head_up", 300)
    assert client.write_gatt_char.await_count == 1


async def test_cancelled_motor_keeps_direct_release_when_notifications_end(bed):
    coordinator, client = bed
    controller = coordinator.controller

    async def end_gesture(_, frame, **_kwargs):
        if frame == app.frame("head_up"):
            coordinator.cancel_command.set()
            await controller.stop_notify()

    client.write_gatt_char.side_effect = end_gesture
    with virtual_clock(), pytest.raises(asyncio.CancelledError):
        await controller.hold_control("head_up", 300)
    assert [call.args[1] for call in client.write_gatt_char.await_args_list] == [
        app.frame("head_up"),
        app.frame("release"),
    ]


async def test_manual_profile_selection(hass):
    from unittest.mock import AsyncMock

    from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
    from custom_components.adjustable_bed.detection import BED_TYPE_DISPLAY_NAMES
    from custom_components.adjustable_bed.profile_id import resolve_profile_id
    from tests.form_helpers import finish_new_bed

    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    flow._app_after_device = "manual_entry"
    flow._finish_with_verify = AsyncMock(return_value={"type": "create_entry"})
    await flow.async_step_select_app()
    await flow.async_step_select_app({const.CONF_BED_TYPE: BED_TYPE_DISPLAY_NAMES["ergoguest"]})
    result = await flow.async_step_manual_entry({"address": "AA:BB:CC:DD:01:42"})
    await finish_new_bed(flow, result)
    saved = flow._finish_with_verify.await_args.args[0]
    assert saved[const.CONF_BED_TYPE] == "ergoguest"
    assert resolve_profile_id(saved) == "ergoguest"


async def test_public_stop_uses_one_release(bed):
    coordinator, client = bed
    started = asyncio.Event()

    async def write(_, payload, **_kwargs):
        if payload == app.frame("head_up"):
            started.set()

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        move = asyncio.create_task(
            coordinator.async_execute_controller_command(lambda c: c.hold_control("head_up", 3000))
        )
        await started.wait()
        await coordinator.async_stop_command()
        await asyncio.gather(move, return_exceptions=True)
    assert [call.args[1] for call in client.write_gatt_char.await_args_list] == [
        app.frame("head_up"),
        app.frame("release"),
    ]


async def test_inquiry_waits_for_movement_and_release(bed):
    coordinator, client = bed
    started = asyncio.Event()
    writes = []

    async def write(_, payload, **_kwargs):
        writes.append((asyncio.get_running_loop().time(), payload))
        if payload == app.frame("head_up"):
            started.set()

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        start = asyncio.get_running_loop().time()
        move = asyncio.create_task(
            coordinator.async_execute_controller_command(lambda c: c.hold_control("head_up", 200))
        )
        await started.wait()
        await coordinator.async_execute_controller_command(
            lambda c: c.run_action("inquiry"), cancel_running=False, resource="*"
        )
        await move
    assert [round((time - start) * 1000) for time, _ in writes] == [0, 100, 500, 800, 1000, 1200]
    assert [payload for _, payload in writes] == [
        app.frame("head_up"),
        app.frame("head_up"),
        *[app.frame("release")] * 4,
    ]


async def test_stop_after_stalled_motor_write(bed):
    coordinator, client = bed
    started = asyncio.Event()

    async def write(_, payload, **_kwargs):
        if payload == app.frame("head_up"):
            started.set()
            await asyncio.Event().wait()

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        move = asyncio.create_task(
            coordinator.async_execute_controller_command(lambda c: c.hold_control("head_up", 200))
        )
        await started.wait()
        await asyncio.wait_for(coordinator.async_stop_command(), 2)
        await asyncio.gather(move, return_exceptions=True)
    assert [call.args[1] for call in client.write_gatt_char.await_args_list] == [
        app.frame("head_up"),
        app.frame("release"),
    ]


async def test_refresh_expiration_behind_gatt_lock(bed):
    coordinator, client = bed
    writes = []
    first = asyncio.Event()

    async def write(_, payload, **_kwargs):
        writes.append((asyncio.get_running_loop().time(), payload))
        first.set()

    async def block_refresh():
        await first.wait()
        async with coordinator.controller.ble_lock:
            await asyncio.sleep(0.36)

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        start = asyncio.get_running_loop().time()
        blocker = asyncio.create_task(block_refresh())
        await coordinator.async_execute_controller_command(lambda c: c.hold_control("head_up", 300))
        await blocker
    assert [(round((time - start) * 1000), payload) for time, payload in writes] == [
        (0, app.frame("head_up")),
        (600, app.frame("release")),
    ]


async def test_flat_keeps_dispatch_schedule_and_first_failure(bed):
    coordinator, client = bed
    writes = []
    error = RuntimeError("first neutral failed")

    async def write(_, payload, **_kwargs):
        writes.append((asyncio.get_running_loop().time(), payload))
        if len(writes) == 1:
            await asyncio.sleep(0.12)
        if len(writes) == 2:
            raise error

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        start = asyncio.get_running_loop().time()
        with pytest.raises(RuntimeError) as raised:
            await coordinator.async_execute_controller_command(lambda c: c.preset_flat())
        assert raised.value is error
        assert [round((time - start) * 1000) for time, _ in writes] == [0, 300, 500, 700]
    assert [payload for _, payload in writes] == [app.frame("flat"), *[app.frame("release")] * 3]


async def test_feedback_staged_and_cleared_on_stop(bed):
    coordinator, client = bed
    controller = coordinator.controller
    await controller.stop_notify()
    notify = client.services.get_characteristic(const.NORDIC_UART_READ_CHAR_UUID)
    packet = bytearray(19)
    packet[0], packet[14], packet[15] = 0xDD, 0x40, 2

    async def subscribe(_, receive):
        receive(notify, packet)
        assert controller.protocol_diagnostics["massage_timer_indicator"] is None

    client.start_notify.side_effect = subscribe
    await controller.start_notify()
    assert controller.protocol_diagnostics["massage_timer_indicator"] == 1
    assert controller.protocol_diagnostics["under_bed_light"] is True
    receive = client.start_notify.await_args.args[1]
    await controller.stop_notify()
    receive(notify, packet)
    assert controller.protocol_diagnostics["massage_timer_indicator"] is None
    assert controller.protocol_diagnostics["under_bed_light"] is None


@pytest.mark.parametrize("bed", [True], indirect=True)
async def test_cover_tap_uses_pulses_without_subscription(hass, bed, monkeypatch):
    coordinator, client = bed
    with pytest.raises(BedNotConnectedError):
        await coordinator.controller.preset_zero_g()
    monkeypatch.setattr(type(coordinator), "motor_pulse_count", property(lambda _: 2))
    cover = "cover.ergoguest_back"
    with virtual_clock():
        await hass.services.async_call("cover", "open_cover", {"entity_id": cover}, blocking=True)
    assert [call.args[1] for call in client.write_gatt_char.await_args_list] == [
        app.frame("head_up"),
        app.frame("head_up"),
        app.frame("release"),
    ]
    state = hass.states.get(cover)
    assert state is not None
    assert state.attributes["hold_release_delay_ms"] == 0


async def test_stop_invalidates_pending_subscription_and_bounds_notify_waits(bed):
    coordinator, client = bed
    controller = coordinator.controller
    await controller.stop_notify()
    notify = client.services.get_characteristic(const.NORDIC_UART_READ_CHAR_UUID)
    packet = bytearray(19)
    packet[0], packet[14], packet[15] = 0xDD, 0x40, 2
    started = asyncio.Event()

    async def subscribe(_, receive):
        receive(notify, packet)
        started.set()
        await asyncio.sleep(0.1)
        receive(notify, packet)

    async def stall(_):
        await asyncio.Event().wait()

    client.start_notify.side_effect = subscribe
    client.stop_notify.side_effect = stall
    with virtual_clock(), pytest.raises(TimeoutError):
        pending = asyncio.create_task(controller.start_notify())
        await started.wait()
        try:
            await controller.stop_notify()
        finally:
            with pytest.raises(BedNotConnectedError):
                await pending
    assert controller.protocol_diagnostics["under_bed_light"] is None

    async def stalled_subscribe(_, receive):
        await stall(receive)

    client.start_notify.side_effect = stalled_subscribe
    with virtual_clock(), pytest.raises(TimeoutError):
        await controller.start_notify()
    with pytest.raises(BedNotConnectedError):
        await controller.preset_zero_g()


@pytest.mark.parametrize(("settles_at", "neutral_at"), [(0.35, 450), (0.55, 550)])
@pytest.mark.parametrize("explicit_release", [True, False])
async def test_public_lease_ends_during_motor_write(
    hass, bed, settles_at, neutral_at, explicit_release
):
    _, client = bed
    entry = er.async_get(hass).async_get("cover.ergoguest_back")
    assert entry is not None and entry.device_id is not None
    target = {"device_id": entry.device_id, "hold_owner": "card", "hold_generation": 1}
    started = asyncio.Event()
    writes = []

    async def write(_, payload, **_kwargs):
        writes.append((asyncio.get_running_loop().time(), payload))
        if payload == app.frame("head_up"):
            started.set()
            await asyncio.sleep(settles_at)

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        move = asyncio.create_task(
            hass.services.async_call(
                const.DOMAIN,
                "hold_control",
                {**target, "control": "head_up", "duration": 0.75 if explicit_release else 0.15},
                blocking=True,
            )
        )
        await started.wait()
        start = writes[0][0]
        if explicit_release:
            await asyncio.sleep(0.15)
            await hass.services.async_call(const.DOMAIN, "stop_all", target, blocking=True)
        await move

    assert [(round((time - start) * 1000), payload) for time, payload in writes] == [
        (0, app.frame("head_up")),
        (neutral_at, app.frame("release")),
    ]
