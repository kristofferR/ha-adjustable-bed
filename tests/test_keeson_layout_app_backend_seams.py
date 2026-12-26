"""Operation-owned Serta release and current paired hold projection regressions."""

import asyncio
from unittest.mock import AsyncMock

import pytest
from homeassistant.helpers import device_registry as dr
from homeassistant.setup import async_setup_component

from custom_components.adjustable_bed.beds.keeson.layout_app import AppController
from custom_components.adjustable_bed.beds.serta_mp_remote import (
    HEAD_TABLE,
    SertaMPRemoteController,
)
from custom_components.adjustable_bed.button import _combined_motor_buttons_for
from custom_components.adjustable_bed.codec import keeson as codec
from custom_components.adjustable_bed.const import DOMAIN
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.services import async_register_services

from .entry_entities import async_add_entry_entities
from .test_keeson_layout_app_hold_admission import _connected_pair, _target

ZERO = bytes.fromhex("e5fe160000000006")
LOCAL = codec.position_target(HEAD_TABLE[1], 0x8000)
HEAD_UP = bytes.fromhex("e5fe160100000005")
# The box drives to the edited target by itself, so Stop ends it with a motor key.
STOP = [HEAD_UP, HEAD_UP, ZERO]


@pytest.fixture(autouse=True)
async def cleanup_targets(hass):
    yield
    for target in hass.data.get("keeson_layout_app_test_targets", []):
        await target.async_shutdown()


async def _serta(hass, monkeypatch):
    target, _controller, client = await _target(hass)
    target._client = client
    controller = SertaMPRemoteController(target)
    target._controller = controller
    monkeypatch.setattr(controller, "_wait", AsyncMock(return_value=False))
    await controller.start_notify()
    client.write_gatt_char.reset_mock()
    monkeypatch.setattr(target, "async_ensure_connected", AsyncMock(return_value=True))
    device = dr.async_get(hass).async_get_or_create_from_info(
        config_entry_id=target.entry.entry_id, device_info=target.device_info
    )
    await async_register_services(hass)
    return target, controller, client, device


async def _call(hass, device, service, **fields):
    await hass.services.async_call(
        DOMAIN, service, {"device_id": [device.id], **fields}, blocking=True
    )


def _frames(client):
    return [call.args[1] for call in client.write_gatt_char.await_args_list]


async def _editing(hass, monkeypatch, target, controller, device, *, disconnect=False):
    started = asyncio.Event()

    async def wait(_ms, *, cleanup=False):
        assert not cleanup
        started.set()
        await target.cancel_command.wait()
        if disconnect:
            controller.on_disconnect()
        return True

    monkeypatch.setattr(controller, "_wait", wait)
    task = asyncio.create_task(
        _call(hass, device, "hold_control", control="head_target_up", duration=60)
    )
    await asyncio.wait_for(started.wait(), 2)
    return task


async def test_stop_during_a_local_edit_writes_the_target_and_then_ends_it(hass, monkeypatch):
    target, controller, client, device = await _serta(hass, monkeypatch)
    editing = await _editing(hass, monkeypatch, target, controller, device)
    await _call(hass, device, "stop_all")
    await asyncio.wait_for(editing, 2)
    assert _frames(client) == [LOCAL, *STOP]


async def test_stop_after_a_finished_local_edit_ends_its_drive(hass, monkeypatch):
    _target, controller, client, device = await _serta(hass, monkeypatch)
    await _call(hass, device, "hold_control", control="head_target_up", duration=0.2)
    assert _frames(client) == [LOCAL]
    await _call(hass, device, "stop_all")
    assert _frames(client) == [LOCAL, *STOP]
    await _call(hass, device, "hold_control", control="head_up", duration=0.1)
    assert _frames(client)[-2:] == [bytes.fromhex("e5fe160100000005"), ZERO]
    await _call(hass, device, "stop_all")
    assert _frames(client)[-1] == ZERO
    assert _frames(client).count(ZERO) == 3


async def test_a_movement_that_replaces_a_local_edit_keeps_its_own_release(
    hass, monkeypatch
):
    target, controller, client, device = await _serta(hass, monkeypatch)
    editing = await _editing(hass, monkeypatch, target, controller, device)
    # A remote key replaces local editing through the same real scheduler.
    # Let just that next control complete finitely after it obtains admission.
    # The worker executes both commands, so changing the wait after replacement
    # starts would be racy. The remote key's single100ms wait can finish on the
    # second call while the existing local200ms wait retains its old coroutine.
    monkeypatch.setattr(controller, "_wait", AsyncMock(return_value=False))
    await _call(hass, device, "hold_control", control="head_up", duration=0.1)
    await asyncio.wait_for(editing, 2)
    assert _frames(client) == [LOCAL, bytes.fromhex("e5fe160100000005"), ZERO]
    await _call(hass, device, "stop_all")
    assert _frames(client)[-1] == ZERO
    assert _frames(client).count(ZERO) == 2


async def test_failed_local_release_preserves_error_and_stop_still_sends_zero(hass, monkeypatch):
    target, controller, client, device = await _serta(hass, monkeypatch)
    editing = await _editing(hass, monkeypatch, target, controller, device)
    error = RuntimeError("local target transport failed")

    async def write(_char, command, **_kwargs):
        if command == LOCAL:
            raise error

    client.write_gatt_char.side_effect = write
    await _call(hass, device, "stop_all")
    with pytest.raises(RuntimeError) as caught:
        await asyncio.wait_for(editing, 2)
    assert caught.value is error
    assert _frames(client) == [LOCAL, *STOP]


async def test_stop_after_a_reconnect_sends_zero(hass, monkeypatch):
    target, controller, client, device = await _serta(hass, monkeypatch)
    editing = await _editing(hass, monkeypatch, target, controller, device, disconnect=True)
    await _call(hass, device, "stop_all")
    await asyncio.wait_for(editing, 2)
    assert _frames(client) == []
    monkeypatch.setattr(controller, "_wait", AsyncMock(return_value=False))
    await controller.start_notify()
    client.write_gatt_char.reset_mock()
    await _call(hass, device, "stop_all")
    assert _frames(client) == [ZERO]


async def _published_buttons(hass, monkeypatch):
    pair, parent, children, triples = await _connected_pair(hass, monkeypatch)
    await async_setup_component(hass, "button", {})
    entities = _combined_motor_buttons_for(pair, list(pair.children.values()))
    for entity in entities:
        entity.entity_id = f"button.current_{entity._motor_key}_{entity._direction}"
    await async_add_entry_entities(hass, pair.entry, "button", entities)
    return pair, parent, children, triples, entities


async def test_actual_auto_fallback_publishes_finite_both_and_registered_press_executes(
    hass, monkeypatch
):
    pair, _parent, _children, triples, entities = await _published_buttons(hass, monkeypatch)
    up = next(entity for entity in entities if entity.entity_id == "button.current_back_up")
    assert hass.states.get(up.entity_id).attributes["held_control"] == "head_up"
    assert pair._automatic_connection_mode
    left, left_ctrl, left_client = triples["left"]
    right, right_ctrl, right_client = triples["right"]
    left._connection_source = "hci0"
    right_client.is_connected = False

    async def exhausted(*, reset_timer=True):
        right._connection_attempt_details.append(
            {"error": "No connection slot available", "selected_source": "hci0"}
        )
        right._connection_attempt_count += 1
        return False

    route = []
    for side, (target, controller, client) in triples.items():

        async def disconnect(side=side, client=client):
            route.append(("disconnect", side))
            client.is_connected = False

        client.disconnect.side_effect = disconnect

        async def connect(side=side, target=target, controller=controller, client=client):
            assert all(
                not peer.is_connected for name, peer in pair.children.items() if name != side
            )
            route.append(("connect", side))
            target._client, target._controller = client, controller
            client.is_connected = True
            controller._wait = AsyncMock(return_value=False)
            await controller.start_notify()
            return True

        monkeypatch.setattr(target, "async_connect", connect)
    monkeypatch.setattr(right, "async_ensure_connected", exhausted)
    with pytest.raises(BedNotConnectedError):
        await pair.async_execute_controller_command(lambda c: c.move_head_up(), side="right")
    monkeypatch.setattr(right, "async_ensure_connected", AsyncMock(return_value=True))
    assert pair.connection_mode == "sequential"
    assert "held_control" not in hass.states.get(up.entity_id).attributes
    assert all("held_control" not in entity.extra_state_attributes for entity in entities)
    # The same existing entity must retain finite execution through HA, not
    # just hide its hold label. Both physical protocols run in one-link order.
    for _child, controller, client in triples.values():
        monkeypatch.setattr(controller, "stop_all", AppController.stop_all.__get__(controller))
        client.write_gatt_char.reset_mock()
    route.clear()
    await hass.services.async_call("button", "press", {"entity_id": up.entity_id}, blocking=True)
    assert route == [
        ("connect", "left"),
        ("disconnect", "left"),
        ("connect", "right"),
        ("disconnect", "right"),
    ]
    for client in (left_client, right_client):
        assert bytes.fromhex("e5fe160100000005") in _frames(client)
        assert _frames(client)[-1] == ZERO
    assert not left.is_connected and not right.is_connected


async def test_local_edit_body_error_propagates_after_target_release_and_later_stop(
    hass, monkeypatch
):
    _coordinator, controller, client, device = await _serta(hass, monkeypatch)
    error = RuntimeError("local edit operation failed")
    monkeypatch.setattr(controller, "_wait", AsyncMock(side_effect=error))
    with pytest.raises(RuntimeError) as caught:
        await _call(hass, device, "hold_control", control="head_target_up", duration=0.2)
    assert caught.value is error
    assert _frames(client) == [LOCAL]
    await _call(hass, device, "stop_all")
    assert _frames(client) == [LOCAL, *STOP]
