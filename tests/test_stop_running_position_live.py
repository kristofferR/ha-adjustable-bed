"""What follows a pressed Stop, on the real coordinator and a simulated star or BOX25 bed."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncGenerator
from dataclasses import dataclass
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from bleak.exc import BleakError
from freezegun import freeze_time
from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import services
from custom_components.adjustable_bed.const import DOMAIN
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from scripts import wire_inputs, wire_snapshot
from tests.test_stop_running_position import STAR_INTERRUPT, STAR_STOP

pytestmark = pytest.mark.usefixtures("mock_coordinator_connected")


@dataclass
class Live:
    coordinator: AdjustableBedCoordinator
    frames: list[bytes]

    async def sent(self, action: Any) -> list[bytes]:
        """Return the key frames an action sends, without wakes and status queries."""
        self.frames.clear()
        await action
        await asyncio.sleep(2)
        return [frame for frame in self.frames if len(frame) > 4]


@contextlib.asynccontextmanager
async def live(
    hass: HomeAssistant, scenario_id: str, *, maker: bytes = b"okin", **entry_data: Any
) -> AsyncGenerator[Live]:
    scenario, layout = wire_inputs.case(scenario_id)
    with freeze_time(wire_snapshot.FROZEN_NOW, real_asyncio=True) as frozen:
        clock = wire_snapshot.FakeClock(frozen)
        with (
            wire_snapshot.deterministic_process_state(scenario.bcrypt_salt, memory_store=False),
            wire_snapshot.virtual_time(clock),
        ):
            client: Any = wire_snapshot.FakeClient(
                wire_snapshot.Recorder(clock), layout, scenario.replies
            )
            data = {
                **wire_snapshot._entry_data(scenario),
                "address": "AA:BB:CC:DD:EE:FF",
                "bed_type": scenario.bed_type,
                "name": "Bed",
                "connection_mode": "always",
                "protocol_variant": scenario.protocol_variant or "auto",
                **entry_data,
            }
            entry = MockConfigEntry(domain=DOMAIN, unique_id=data["address"], data=data)
            entry.add_to_hass(hass)
            bed = Live(AdjustableBedCoordinator(hass, entry), [])
            read, write = client.read_gatt_char, client.write_gatt_char

            async def reading(char: Any, **kwargs: Any) -> bytes:
                if "00002a29" in str(getattr(char, "uuid", char)).lower():
                    return maker
                try:
                    return bytes(await read(char, **kwargs))
                except ValueError:
                    raise BleakError("not readable") from None

            async def writing(char: Any, frame: bytes, *args: Any, **kwargs: Any) -> None:
                bed.frames.append(bytes(frame))
                await write(char, frame, *args, **kwargs)

            async def connect(*_args: Any, **_kwargs: Any) -> Any:
                client.is_connected = True
                return client

            client.read_gatt_char, client.write_gatt_char = reading, writing
            with patch(
                "custom_components.adjustable_bed.coordinator_connection.establish_connection",
                side_effect=connect,
            ):
                try:
                    assert await bed.coordinator.async_connect()
                    yield bed
                finally:
                    await bed.coordinator.async_shutdown()


@pytest.mark.parametrize("target", [5, 40])
async def test_a_move_to_a_position_ends_with_a_release(hass: HomeAssistant, target: int) -> None:
    """The seek overshoots 40 and reverses. Nobody presses Stop."""
    async with live(hass, "starcode_m5x5", maker=b"star") as bed:
        coordinator = bed.coordinator
        readings = AsyncMock(side_effect=[20.0, 10.0, 5.0] if target == 5 else [20.0, 60.0, 50.0, 40.0])
        with patch.object(coordinator, "_async_read_seek_position", readings):
            sent = await bed.sent(
                coordinator.async_seek_position(
                    "back",
                    target,
                    lambda ctrl: ctrl.move_back_up(),
                    lambda ctrl: ctrl.move_back_down(),
                    lambda ctrl: ctrl.move_back_stop(),
                )
            )
        assert STAR_INTERRUPT not in sent
        assert sent[-1] == STAR_STOP


async def test_a_timed_move_ends_with_a_release(hass: HomeAssistant) -> None:
    async with live(hass, "starcode_m5x5", maker=b"star") as bed:
        coordinator = bed.coordinator
        motor = coordinator.controller.motor_control_specs[0].key
        move, *_ = await services._timed_move_plan(coordinator, coordinator, [], motor, "up", 500)
        sent = await bed.sent(coordinator.async_execute_controller_command(move))
        assert STAR_INTERRUPT not in sent
        assert sent[-1] == STAR_STOP
