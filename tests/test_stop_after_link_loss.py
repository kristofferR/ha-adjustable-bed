"""A STOP whose link drops before its first frame did not stop anything."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock

import pytest

from custom_components.adjustable_bed.errors import BedNotConnectedError
from tests.hold_lease_wire import virtual_clock
from tests.test_shared_action_hardening import beds


@pytest.mark.parametrize("bed_type", ["okin_handle", "mlily_classic"])
@pytest.mark.parametrize("route", ["bed", "cover"])
@pytest.mark.parametrize("dropped", ["before", "after"])
async def test_stop_fails_only_if_its_frame_never_left(hass, bed_type, route, dropped) -> None:
    async with beds(hass, count=1) as made:
        bed = made.items[0]
        bed._bed_type = bed_type
        controller, client = bed.controller, bed.client
        client.write_gatt_char = AsyncMock()

        def drop() -> None:
            client.is_connected = False
            bed._on_disconnect(client)

        async def stop_after_pause() -> None:
            await asyncio.sleep(0.1)
            if client.is_connected:
                await controller._write_gatt_with_retry("char", b"stop", cancel_event=asyncio.Event())
            await asyncio.sleep(0.1)

        controller.stop_all = stop_after_pause
        with virtual_clock():
            asyncio.get_running_loop().call_later(0.05 if dropped == "before" else 0.15, drop)
            stop = (
                bed.async_stop_command()
                if route == "bed"
                else bed.async_stop_motor(lambda ctrl: ctrl.stop_all(), "motor:back")
            )
            if dropped == "before":
                with pytest.raises(BedNotConnectedError):
                    await stop
            else:
                await stop
        assert client.write_gatt_char.await_count == (0 if dropped == "before" else 1)
