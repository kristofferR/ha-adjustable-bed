"""App-specific Kaidi release sequences across BLE write failures."""

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest
from bleak.exc import BleakError

from custom_components.adjustable_bed.profiles.comfy import ComfyProfile
from tests.hold_lease_wire import virtual_clock
from tests.test_comfy import make_controller as comfy
from tests.test_isleep import make_controller as isleep
from tests.test_isleep import notify, packets
from tests.test_rize import make_controller as rize


@pytest.mark.parametrize(
    ("factory", "releases"),
    [
        (lambda: isleep(132), [3, 6, 124, 133, 9]),
        (lambda: rize(141, split=True), [21, 24]),  # Clarity has no all-motor release.
        (lambda: rize(129, split=False), [3, 6, 9]),
        (lambda: comfy("komfyd", 130), [3, 6, 9]),
        (lambda: comfy("comfyds", 130), [3, 6, 9]),
    ],
)
async def test_stop_attempts_remaining_axes_before_raising_first_failure(factory, releases):
    controller, co, client = factory()
    co.cancel_command.set()
    attempts = []

    async def write(*args, **kwargs):
        attempts.append(clock.now)
        if len(attempts) == 1:
            raise BleakError("first release failed")
        if len(attempts) == len(releases):
            raise BleakError("last release failed")

    client.write_gatt_char.side_effect = write
    with virtual_clock() as clock, pytest.raises(BleakError, match="first release failed"):
        await controller.stop_all()
    assert [frame[11] for frame in packets(client)] == releases
    assert attempts[1] - attempts[0] >= 0.05


@pytest.mark.parametrize("change", ["connection", "session", "roster"])
async def test_stop_never_retargets_the_remaining_axes(change):
    controller, co, client = isleep(132)
    replacement = MagicMock(is_connected=True, write_gatt_char=AsyncMock())

    async def change_session(*args, **kwargs):
        if change == "connection":
            co.client = replacement
        elif change == "session":
            controller.on_disconnect()
        else:
            controller._target += 1

    client.write_gatt_char.side_effect = change_session
    with pytest.raises(ConnectionError):
        await controller.stop_all()
    assert [frame[11] for frame in packets(client)] == [3]
    replacement.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("app", ("komfyd", "comfyds"))
@pytest.mark.parametrize("all_axes", (False, True))
async def test_acknowledged_axis_stop_cannot_cover_remaining_axes_on_a_new_link(app, all_axes):
    controller, co, client = comfy(app, 130)
    replacement = MagicMock(is_connected=True, write_gatt_char=AsyncMock())

    async def acknowledge_then_replace(*_args, **_kwargs):
        controller.on_disconnect()
        co.client = replacement

    client.write_gatt_char.side_effect = acknowledge_then_replace
    if all_axes:
        with pytest.raises(ConnectionError, match="session changed during STOP"):
            await controller.stop_all()
    else:
        await controller.move_back_stop()
    assert [frame[11] for frame in packets(client)] == [3]
    replacement.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize(
    "factory",
    [
        lambda: isleep(132),
        lambda: rize(129, split=False),
        lambda: comfy("komfyd", 130),
        lambda: comfy("comfyds", 130),
    ],
)
async def test_queued_stop_rechecks_the_mesh_address(factory, monkeypatch):
    controller, _, client = factory()
    monkeypatch.setattr(ComfyProfile, "first_write_s", 0)
    async with controller._ble_lock:
        stop = asyncio.create_task(controller.stop_all())
        await asyncio.sleep(0)
        assert not stop.done()
        notify(controller, "0300000000ffffeeddccbbaa04030201")
        assert controller._target == 0x01020304
    with pytest.raises(ConnectionError):
        await stop
    client.write_gatt_char.assert_not_awaited()


async def test_isleep_stop_queued_at_ble_lock_cannot_use_a_replacement_link():
    controller, co, client = isleep(132)
    async with controller._ble_lock:
        stop = asyncio.create_task(controller.stop_all())
        await asyncio.sleep(0)
        co.client = MagicMock(is_connected=True, write_gatt_char=AsyncMock())
    with pytest.raises(ConnectionError):
        await stop
    client.write_gatt_char.assert_not_awaited()
    co.client.write_gatt_char.assert_not_awaited()


async def test_stop_preserves_the_original_write_error_when_the_link_changes():
    controller, co, client = isleep(132)

    async def replace_then_fail(*args, **kwargs):
        co.client = MagicMock(is_connected=True, write_gatt_char=AsyncMock())
        raise BleakError("failed on the original link")

    client.write_gatt_char.side_effect = replace_then_fail
    with pytest.raises(BleakError, match="original link"):
        await controller.stop_all()
    assert [frame[11] for frame in packets(client)] == [3]
    co.client.write_gatt_char.assert_not_awaited()
