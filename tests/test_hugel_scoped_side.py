"""Side validation for Hugel's registered gesture release."""

import asyncio

import pytest
from homeassistant.exceptions import ServiceValidationError

from tests.hold_lease_wire import virtual_clock
from tests.test_hugel import MOVE, STOP, _writes
from tests.test_hugel import registered_bed as registered_bed
from tests.test_hugel import runtime as runtime


async def test_wrong_side_release_leaves_hugel_hold_running(runtime, registered_bed):
    target, _client, _writer, _notify, bus = runtime
    token = {"hold_owner": "card", "hold_generation": 1}
    with virtual_clock():
        assert await target.async_connect()
        bus.call.reset_mock()
        movement = asyncio.create_task(
            registered_bed("hold_control", control="back_up", duration=.75, **token)
        )
        try:
            await asyncio.sleep(.31)
            assert _writes(bus) == [MOVE]
            with pytest.raises(ServiceValidationError) as error:
                await registered_bed("stop_all", side="left", **token)
            assert error.value.translation_key == "side_not_supported"
            await asyncio.sleep(.31)
            assert _writes(bus) == [MOVE, MOVE]
        finally:
            await registered_bed("stop_all", **token)
            await movement
        assert _writes(bus) == [MOVE, MOVE, STOP]
    target._cancel_disconnect_timer()
