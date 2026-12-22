"""A FitBed or Glamour controller on a scripted FFE1 link, for unit tests."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

from custom_components.adjustable_bed.beds.builder import BuildContext
from custom_components.adjustable_bed.beds.fitbed import controller as fitbed
from custom_components.adjustable_bed.beds.glamour import controller as glamour
from custom_components.adjustable_bed.beds.heka.transport import Link
from custom_components.adjustable_bed.const import BED_TYPE_FITBED
from custom_components.adjustable_bed.controller_state import ControllerState
from custom_components.adjustable_bed.profiles.heka import IO
from tests.test_generic_services import target

ADDRESS = "AA:BB:CC:DD:EE:FF"
type Reply = str | tuple[str, ...] | Callable[[str], str | tuple[str, ...]]


async def connected(
    bed_type: str, variant: str, data: Mapping[str, Any] | None = None, *, name: str | None = None
):
    """The controller setup builds, subscribed, and the coordinator holding its state."""
    co, _ = target(bed_type)
    co.address, co.hass = ADDRESS, MagicMock()
    co.cancel_command = asyncio.Event()
    co.entry = SimpleNamespace(
        data=dict(data or {}),
        async_create_background_task=lambda _hass, coro, _name: asyncio.create_task(coro),
    )
    co.client = MagicMock(address=ADDRESS, is_connected=True)
    co.client.write_gatt_char = AsyncMock()
    state = co.controller_state = ControllerState()

    def publish(*updates) -> None:
        state.update({update.key: update.value for update in updates})

    co.handle_controller_state_updates.side_effect = publish
    module = fitbed if bed_type == BED_TYPE_FITBED else glamour
    bed: Any = await module.build_controller(
        BuildContext(
            coordinator=co, bed_type=bed_type, variant=variant, client=None, advertisement_name=name
        )
    )
    co.capability_controller = co.controller = bed
    bed._link = Link(
        co.client, MagicMock(uuid=IO, properties=["notify", "write"]), lambda: True, ready=True
    )

    async def execute(command, **_kwargs):
        await command(bed)

    co.async_execute_controller_command = AsyncMock(side_effect=execute)
    return co, bed


def script(co, bed, replies: Mapping[str, Reply]) -> None:
    """Answer each written frame that starts with a key. The longest key wins."""

    def write(_char, data, **_kwargs):
        text = bytes(data).hex()
        key = max((key for key in replies if text.startswith(key)), key=len, default=None)
        if key is None:
            return
        reply = replies[key]
        if callable(reply):
            reply = reply(text)
        items: tuple[Any, ...] = (reply,) if isinstance(reply, str) else tuple(reply)
        for item in items:
            bed.receive(bed.live(), bytes.fromhex(item))

    co.client.write_gatt_char.side_effect = write


def writes(co) -> list[str]:
    return [bytes(call.args[1]).hex() for call in co.client.write_gatt_char.await_args_list]


async def answered(bed) -> None:
    """Let the queued answers to pushes go out."""
    if (task := bed.live().answering) is not None:
        await task
