"""Smart Life Base sessions use the corrected UART route and timing."""

import asyncio
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from homeassistant.exceptions import ServiceValidationError

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.beds.sleep_assistant import state_keys as keys
from custom_components.adjustable_bed.beds.sleep_assistant.smart_life_base import (
    SmartLifeBaseController,
)
from custom_components.adjustable_bed.codec import sleep_assistant as codec
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.profiles import smart_life_base as app
from custom_components.adjustable_bed.state_keys import UNDER_BED_LIGHTS_ON
from tests.hold_lease_wire import _tool, virtual_clock
from tests.test_controller_contract import _FactoryCoordinator


async def test_receiver_startup_hold_release_and_feedback() -> None:
    tool = _tool()
    coordinator = _FactoryCoordinator()
    coordinator.record_command_trace = Mock()
    coordinator.bed_type = const.BED_TYPE_SMART_LIFE_BASE
    coordinator.entry.data.update(
        {
            const.CONF_BLE_DEVICE_NAME: "KSBT001020304",
            app.CONF_SLEEP_LAYOUT: "dual",
        }
    )

    def publish(*updates):
        coordinator.controller_state.update((update.key, update.value) for update in updates)

    coordinator.handle_controller_state_updates = publish
    with virtual_clock() as clock:
        recorder = tool.Recorder(clock)
        coordinator.client = client = tool.FakeClient(
            recorder,
            {
                "services": {codec.SERVICE: [codec.WRITE, codec.NOTIFY]},
                "properties": {
                    codec.WRITE: ["write", "write-without-response"],
                    codec.NOTIFY: ["notify"],
                },
            },
            {},
        )
        controller = await create_controller(coordinator, coordinator.bed_type, None, client)
        assert isinstance(controller, SmartLifeBaseController)
        coordinator.controller = controller
        await controller.async_discover_capabilities()
        await controller.async_on_connect(
            SimpleNamespace(async_start_notify=controller.start_notify)
        )
        sent = [(event[2], event[3]) for event in recorder.events if isinstance(event[2], bool)]
        assert sent == [
            (False, b"7D0E0004030201AB546B"),
            (False, b"79031602016A"),
            (False, b"7102060680"),
            *((False, bytes.fromhex("aa03000a00040100000000faf355")),) * 3,
        ]
        payloads = [
            call.kwargs["payload"] for call in coordinator.record_command_trace.call_args_list
        ]
        assert payloads[0] == {"hex": "**REDACTED**", "length": 20}
        sender, notify = client._subscribers[0]
        packet = bytearray(16)
        packet[0], packet[9], packet[10], packet[15] = 0x8A, 63, 17, 1
        notify(sender, packet)
        assert coordinator.controller_state[keys.HEART["left"]] == 63
        assert coordinator.controller_state[keys.BREATH["left"]] == 17

        recorder.events.clear()
        task = asyncio.create_task(controller.hold_control("head_up", 5000))
        await asyncio.sleep(0.15)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        sent = [(event[0], event[2], event[3]) for event in recorder.events]
        assert [frame for _, _, frame in sent] == [
            bytes.fromhex("aa03000a00040101000000f9f355"),
            bytes.fromhex("aa03000a00040101000000f9f355"),
            bytes.fromhex("aa03000a00040100000000faf355"),
        ]
        assert all(response is False for _, response, _ in sent)
        assert sent[1][0] - sent[0][0] == pytest.approx(0.1)
        assert sent[2][0] - sent[0][0] == pytest.approx(0.25)


@pytest.mark.parametrize(("action", "release_count"), (("lights_toggle", 3), ("lights_on", 4)))
@pytest.mark.parametrize("immediate_feedback", (False, True))
async def test_light_actions_require_fresh_feedback(
    action: str, release_count: int, immediate_feedback: bool
) -> None:
    tool = _tool()
    coordinator = _FactoryCoordinator()
    coordinator.record_command_trace = Mock()
    coordinator.bed_type = const.BED_TYPE_SMART_LIFE_BASE
    coordinator.entry.data[const.CONF_HAS_LIGHT] = True

    def publish(*updates):
        coordinator.controller_state.update((update.key, update.value) for update in updates)

    coordinator.handle_controller_state_updates = publish
    light_off = bytearray.fromhex("dd000000000000000000000000000000000000")
    light_on = bytearray(light_off)
    light_on[14] = 0x40
    toggle = "aa03000a00040100000200f8f355"
    release = "aa03000a00040100000000faf355"
    replies = {f"write:{toggle}": light_on.hex()} if immediate_feedback else {}

    with virtual_clock() as clock:
        recorder = tool.Recorder(clock)
        coordinator.client = client = tool.FakeClient(
            recorder,
            {
                "services": {codec.SERVICE: [codec.WRITE, codec.NOTIFY]},
                "properties": {codec.WRITE: ["write"], codec.NOTIFY: ["notify"]},
            },
            replies,
        )
        controller = await create_controller(coordinator, coordinator.bed_type, None, client)
        assert isinstance(controller, SmartLifeBaseController)
        coordinator.controller = controller
        await controller.async_discover_capabilities()
        await controller.start_notify()
        sender, notify = client._subscribers[0]
        notify(sender, light_off)
        recorder.events.clear()

        coordinator.cancel_command.set()
        await getattr(controller, action)()
        assert coordinator.controller_state[UNDER_BED_LIGHTS_ON] is False
        assert not recorder.events
        coordinator.cancel_command.clear()

        await getattr(controller, action)()
        first_writes = [event[3].hex() for event in recorder.events]
        assert first_writes == [toggle, *([release] * release_count)]
        if immediate_feedback:
            assert coordinator.controller_state[UNDER_BED_LIGHTS_ON] is True
        else:
            assert coordinator.controller_state[UNDER_BED_LIGHTS_ON] is None
            with pytest.raises(ServiceValidationError) as exc:
                await controller.lights_off()
            assert exc.value.translation_key == "sleep_assistant_light_unknown"
            # It asked with the zero status inquiry; no report came.
            assert [event[3].hex() for event in recorder.events] == [*first_writes, release]
            notify(sender, light_on)

        replies.clear()
        recorder.events.clear()
        await controller.lights_off()
        assert [event[3].hex() for event in recorder.events] == [toggle, *([release] * 4)]
        assert coordinator.controller_state[UNDER_BED_LIGHTS_ON] is None


async def test_first_light_press_after_reconnect_asks_and_waits_for_the_state() -> None:
    tool = _tool()
    coordinator = _FactoryCoordinator()
    coordinator.record_command_trace = Mock()
    coordinator.bed_type = const.BED_TYPE_SMART_LIFE_BASE
    coordinator.entry.data[const.CONF_HAS_LIGHT] = True

    def publish(*updates):
        coordinator.controller_state.update((update.key, update.value) for update in updates)

    coordinator.handle_controller_state_updates = publish
    light_off = bytearray.fromhex("dd000000000000000000000000000000000000")
    toggle = "aa03000a00040100000200f8f355"
    zero = "aa03000a00040100000000faf355"

    with virtual_clock() as clock:
        recorder = tool.Recorder(clock)
        coordinator.client = client = tool.FakeClient(
            recorder,
            {
                "services": {codec.SERVICE: [codec.WRITE, codec.NOTIFY]},
                "properties": {codec.WRITE: ["write"], codec.NOTIFY: ["notify"]},
            },
            {},
        )
        controller = await create_controller(coordinator, coordinator.bed_type, None, client)
        coordinator.controller = controller
        await controller.async_discover_capabilities()
        await controller.start_notify()
        sender, notify = client._subscribers[0]
        recorder.events.clear()

        pressed = asyncio.create_task(controller.lights_on())
        while not recorder.events and not pressed.done():
            await asyncio.sleep(0)
        assert [event[3].hex() for event in recorder.events] == [zero]
        assert not pressed.done()
        notify(sender, light_off)
        await pressed
        assert [event[3].hex() for event in recorder.events][1] == toggle


@pytest.mark.parametrize("marker", (0x89, 0x8A, 0x8D))
def test_sleep_payloads_are_private(marker: int) -> None:
    assert codec.private_notification(bytes((marker, 0x63, 0x11)))
    assert not codec.private_notification(bytes((0xDD, 0x63, 0x11)))
