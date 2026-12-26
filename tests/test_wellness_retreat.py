"""The Wellness Retreat setup and release use the chosen receiver and side."""

import asyncio
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.beds.sleep_assistant.wellness_retreat import (
    WellnessRetreatController,
)
from custom_components.adjustable_bed.codec import sleep_assistant as codec
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.state_keys import MASSAGE_TIMER_MINUTES
from tests.hold_lease_wire import _tool, virtual_clock
from tests.test_controller_contract import _FactoryCoordinator


@pytest.mark.parametrize(("layout", "names"), [
    ("relax", {"preset_reading": "Position M"}),
    ("renew", {"wellness_retreat_music": "Position I", "preset_reading": "Position II",
               "preset_tv": "Position III"}),
    ("restore", {}),
    ("rewind", {"preset_reading": "Position I", "preset_tv": "Position II"}),
])
def test_positions_carry_the_marks_of_the_remote(layout, names) -> None:
    controller = WellnessRetreatController(_FactoryCoordinator(), layout, "Bed12345678")
    shown = {spec.key: spec.name for spec in controller.controller_button_specs}
    assert {key: name for key, name in shown.items() if name.startswith("Position")} == names
    replaced = controller.replaced_standard_button_keys
    assert replaced == {key for key in names if key.startswith("preset_")}


@pytest.mark.parametrize("without_response", (True, False))
async def test_session_and_cancelled_movement(without_response: bool) -> None:
    tool = _tool()
    coordinator = _FactoryCoordinator()
    coordinator.record_command_trace = Mock()

    def publish(*updates):
        coordinator.controller_state.update((update.key, update.value) for update in updates)

    coordinator.handle_controller_state_updates = publish
    coordinator.handle_controller_state_update = (
        lambda key, value: coordinator.controller_state.update({key: value})
    )
    coordinator.entry.data.update({
        const.CONF_PRODUCT_TYPE: "renew",
        const.CONF_BLE_DEVICE_NAME: "Bed12345678",
    })
    coordinator.bed_type = const.BED_TYPE_WELLNESS_RETREAT
    properties = ["write", "write-without-response"] if without_response else ["write"]
    with virtual_clock() as clock:
        recorder = tool.Recorder(clock)
        coordinator.client = client = tool.FakeClient(
            recorder,
            {
                "services": {codec.SERVICE: [codec.WRITE, codec.NOTIFY]},
                "properties": {codec.WRITE: properties, codec.NOTIFY: ["notify"]},
            },
            {},
        )
        controller = await create_controller(coordinator, coordinator.bed_type, None, client)
        assert isinstance(controller, WellnessRetreatController)
        await controller.async_on_connect(
            SimpleNamespace(async_start_notify=controller.start_notify)
        )
        assert coordinator.record_command_trace.call_args.kwargs["payload"] == {
            "hex": "**REDACTED**",
            "length": 20,
        }
        sender, notify = client._subscribers[0]
        controller.select_side("side_a")
        notify(sender, bytearray.fromhex("01000000000000000001010000000100000000000000"))
        assert coordinator.controller_state[MASSAGE_TIMER_MINUTES] == 10
        task = asyncio.create_task(controller.hold_control("tilt_up", 5000))
        await asyncio.sleep(0.05)
        controller.select_side("side_b")
        assert coordinator.controller_state[MASSAGE_TIMER_MINUTES] is None
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        writes = [(event[2], event[3]) for event in recorder.events if isinstance(event[2], bool)]
        assert writes == [
            (not without_response, b"7D0E0012345678AB54C1"),
            (not without_response, bytes.fromhex("aa03000b0004015000000001a9f355")),
            (not without_response, bytes.fromhex("aa03000b0004010000000001f9f355")),
        ]
