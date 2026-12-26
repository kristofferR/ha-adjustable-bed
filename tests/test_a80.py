"""Progressive Sleep A80 frozen frames and controller entry points."""

import asyncio
import json
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.adjustable_bed.beds.jiecang import a80
from custom_components.adjustable_bed.codec import jiecang as codec
from custom_components.adjustable_bed.profiles.jiecang import A80_MODELS, A80_STOP

_VECTORS = json.loads((Path(__file__).parent / "fixtures/a80_vectors.json").read_text())


@pytest.mark.parametrize("name,opcode,payload,literal", _VECTORS, ids=[v[0] for v in _VECTORS])
def test_frozen_encoder_vectors(name, opcode, payload, literal):
    assert codec.frame(opcode, bytes.fromhex(payload)) == bytes.fromhex(literal), name


def _service(key, properties):
    route = codec.TRANSPORTS[key]
    write = SimpleNamespace(uuid=route.write_uuid, properties=properties)
    notify = SimpleNamespace(uuid=route.notify_uuid, properties=["notify"])
    return SimpleNamespace(uuid=route.service_uuid, characteristics=[write, notify])


def _client(first="g3", second="g1"):
    services = [_service(first, ["write", "write-without-response"])]
    if second is not None:
        services.append(_service(second, ["write-without-response"]))
    return SimpleNamespace(
        is_connected=True,
        services=services,
        write_gatt_char=AsyncMock(),
        start_notify=AsyncMock(),
        stop_notify=AsyncMock(),
    )


def _controller(client, *, model="pro"):
    coordinator = MagicMock(
        client=client, cancel_command=asyncio.Event(), motor_pulse_count=4,
        position_started_at=None, position_sides={},
    )
    controller = a80.A80Controller(coordinator, model=A80_MODELS[model])
    controller.leased_hold_refreshes = MagicMock(return_value=None)
    return controller, coordinator


@pytest.mark.parametrize(
    "first,second,write_uuid,notify_uuid",
    [("g3", None, "fe61", "fe62"), ("g1", None, "ff01", "ff02"),
     ("g3", "g1", "fe61", "fe62"), ("g1", "g3", "ff01", "ff02")],
)
async def test_first_service_keeps_characteristic_context(first, second, write_uuid, notify_uuid):
    client = _client(first, second)
    controller, _ = _controller(client)
    await controller.async_discover_capabilities()
    await controller.start_notify()
    await controller.preset_flat()
    write, notify = client.services[0].characteristics
    assert write.uuid == f"0000{write_uuid}-0000-1000-8000-00805f9b34fb"
    assert notify.uuid == f"0000{notify_uuid}-0000-1000-8000-00805f9b34fb"
    client.start_notify.assert_awaited_once()
    assert client.start_notify.await_args.args[0] is notify
    client.write_gatt_char.assert_awaited_once_with(
        write, bytes.fromhex("F1F1080200000A7E"), response=True
    )


async def test_memory_only_release_and_sunday_clock(monkeypatch):
    client = _client()
    controller, _ = _controller(client, model="elite")
    await controller.async_discover_capabilities()
    assert tuple(spec.key for spec in controller.motor_control_specs) == ("back", "legs", "head")
    pause = AsyncMock(return_value=False)
    monkeypatch.setattr(controller, "_pause", pause)
    monkeypatch.setattr(a80.dt_util, "now", lambda: datetime(2026, 12, 6, 7, 8, 9))
    await controller.preset_memory(2)
    await controller.sync_clock()
    assert pause.await_args_list[0].args[0] == 200
    assert [call.args[1] for call in client.write_gatt_char.await_args_list] == [
        codec.memory(2, payload=codec.BILATERAL),
        codec.LONG_RELEASE,
        bytes.fromhex("F1F15007380C0607070809C07E"),
    ]


@pytest.mark.parametrize("replace_link", [False, True])
async def test_cancelled_hold_only_stops_its_own_session(replace_link):
    client = _client()
    controller, coordinator = _controller(client)
    await controller.async_discover_capabilities()
    replacement = _client()

    async def cancel_after_motion(_char, frame, **_kwargs):
        if frame != A80_STOP:
            coordinator.cancel_command.set()
            if replace_link:
                coordinator.client = replacement
                await controller.async_discover_capabilities()

    client.write_gatt_char.side_effect = cancel_after_motion
    await controller.move_back_up()
    frames = [call.args[1] for call in client.write_gatt_char.await_args_list]
    assert frames == [codec.motion("back", True, codec.BILATERAL)] + (
        [] if replace_link else [A80_STOP]
    )
    replacement.write_gatt_char.assert_not_awaited()


async def test_status_dispatch_is_bounded_and_old_callbacks_are_ignored():
    client = _client()
    controller, _ = _controller(client)
    await controller.async_discover_capabilities()
    await controller.start_notify()
    notify, receive = client.start_notify.await_args.args
    receive(notify, bytearray.fromhex("F2 F2 01 FF 01 02 03 04"))
    assert controller.protocol_diagnostics["motor_tokens"] is None
    receive(notify, bytearray.fromhex("F2 F2 01 FF 01 02 03 04 40 00 00"))
    assert controller.protocol_diagnostics["motor_tokens"] == (1, 2, 3, 4)
    receive(notify, bytearray.fromhex("F2 F2 06 FF 02 00 04 00 00 00"))
    assert controller.protocol_diagnostics["massage_tokens"] == (2, 0, 4, 0)
    await controller.async_discover_capabilities()
    receive(notify, bytearray.fromhex("F2 F2 01 FF 01 02 03 04 40 00 00"))
    assert controller.protocol_diagnostics["motor_tokens"] is None


@pytest.mark.parametrize("model,motor_count", [("classic", 2), ("pro", 2), ("elite", 3)])
async def test_setup_model_reaches_the_factory(hass, monkeypatch, model, motor_count):
    from custom_components.adjustable_bed import const
    from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
    from custom_components.adjustable_bed.controller_factory import create_controller

    flow = AdjustableBedConfigFlow()
    flow.context = {}
    flow.hass = hass
    flow._manual_data = {const.CONF_BED_TYPE: const.BED_TYPE_PROGRESSIVE_SLEEP}
    finish = AsyncMock()
    monkeypatch.setattr(flow, "_finish_with_verify", finish)
    assert (await flow.async_step_profile_questions())["step_id"] == "profile_questions"
    await flow.async_step_profile_questions({const.CONF_PRODUCT_TYPE: model})
    saved = finish.await_args.args[0]
    assert saved[const.CONF_MOTOR_COUNT] == motor_count
    accessories = model != "classic"
    assert saved[const.CONF_HAS_MASSAGE] is accessories
    coordinator = MagicMock(hass=hass, entry=SimpleNamespace(data=saved))
    controller = await create_controller(coordinator, const.BED_TYPE_PROGRESSIVE_SLEEP, None, None)
    assert len(controller.motor_control_specs) == motor_count
    assert controller.supports_massage is accessories
    assert controller.supports_light_state_feedback is accessories
    assert (controller.alarm_capability is not None) is accessories


@pytest.mark.parametrize("model", ("classic", "pro"))
async def test_startup_subscribes_before_supported_status_queries(monkeypatch, model):
    client = _client()
    controller, _ = _controller(client, model=model)
    await controller.async_discover_capabilities()

    async def after_subscribe(delay, _cancel):
        assert delay == 600
        client.start_notify.assert_awaited_once()
        client.write_gatt_char.assert_not_awaited()
        return False

    monkeypatch.setattr(controller, "_pause", after_subscribe)
    await controller.async_on_connect(SimpleNamespace(async_start_notify=controller.start_notify))
    assert [call.args[1] for call in client.write_gatt_char.await_args_list] == [
        codec.query(b"\x01\x00"),
        *([codec.query(b"\x08\x00")] if model == "pro" else []),
    ]


async def test_light_turn_on_uses_readback_and_refreshes_after_toggle(monkeypatch):
    client = _client()
    controller, _ = _controller(client)
    await controller.async_discover_capabilities()
    await controller.start_notify()
    notify, receive = client.start_notify.await_args.args
    query = bytes.fromhex("F1F100020100037E")
    toggle = bytes.fromhex("F1F10F020000117E")
    queries = 0

    async def write(_char, frame, **_kwargs):
        nonlocal queries
        if frame == toggle:
            receive(notify, bytearray.fromhex("F2F201050A141E2800007E"))
        if frame == query:
            queries += 1
            if queries == 2:
                assert controller.protocol_diagnostics["lamp_on"] is None
            lamp = "00" if queries == 1 else "40"
            receive(notify, bytearray.fromhex(f"F2F201050A141E28{lamp}007E"))

    pause = AsyncMock(return_value=False)
    monkeypatch.setattr(controller, "_pause", pause)
    client.write_gatt_char.side_effect = write

    await controller.lights_on()
    await controller.lights_on()

    assert [call.args[1] for call in client.write_gatt_char.await_args_list] == [query, toggle, query]
    assert controller.protocol_diagnostics["lamp_on"] is True
    assert pause.await_args.args[0] == 600


async def test_light_missing_report_cannot_toggle(monkeypatch):
    from homeassistant.exceptions import ServiceValidationError

    client = _client()
    controller, _ = _controller(client)
    await controller.async_discover_capabilities()
    monkeypatch.setattr(a80, "LIGHT_REPORT_WAIT_SECONDS", 0)

    with pytest.raises(ServiceValidationError) as raised:
        await controller.lights_off()

    assert raised.value.translation_key == "light_state_unknown"
    assert [call.args[1] for call in client.write_gatt_char.await_args_list] == [
        bytes.fromhex("F1F100020100037E")
    ]


async def test_first_matching_service_with_missing_roles_does_not_fall_through():
    from homeassistant.exceptions import ServiceValidationError

    client = _client()
    client.services[0].characteristics.pop()
    controller, _ = _controller(client)
    with pytest.raises(ServiceValidationError):
        await controller.async_discover_capabilities()
    client.write_gatt_char.assert_not_awaited()


async def test_write_without_response_when_that_is_the_only_supported_mode():
    client = _client()
    write = client.services[0].characteristics[0]
    write.properties = ["write-without-response"]
    controller, _ = _controller(client)
    await controller.async_discover_capabilities()
    await controller.stop_all()
    client.write_gatt_char.assert_awaited_once_with(write, A80_STOP, response=False)


@pytest.mark.parametrize("failure", [OSError, TimeoutError])
async def test_ambiguous_recall_releases_on_original_link(monkeypatch, failure):
    client = _client()
    controller, _ = _controller(client)
    await controller.async_discover_capabilities()
    monkeypatch.setattr(controller, "_pause", AsyncMock(return_value=False))
    monkeypatch.setattr(a80, "_GATT_TIMEOUT", 0.02)

    async def ambiguous(_char, frame, **_kwargs):
        if frame != codec.LONG_RELEASE:
            if failure is TimeoutError:
                await asyncio.Event().wait()
            raise failure

    client.write_gatt_char.side_effect = ambiguous
    with pytest.raises(failure):
        await controller.preset_memory(1)
    assert [call.args[1] for call in client.write_gatt_char.await_args_list] == [
        codec.memory(1, payload=codec.BILATERAL),
        codec.LONG_RELEASE,
    ]


async def test_cancel_before_backend_submission_sends_no_recall_or_release(monkeypatch):
    client = _client()
    controller, coordinator = _controller(client)
    await controller.async_discover_capabilities()
    waiting = asyncio.Event()

    async def pause(*_args):
        waiting.set()
        return False

    monkeypatch.setattr(controller, "_pause", pause)
    async with controller._ble_lock:
        recall = asyncio.create_task(controller.preset_memory(1))
        await waiting.wait()
        coordinator.cancel_command.set()
    await recall
    client.write_gatt_char.assert_not_awaited()


async def test_cancelled_recall_with_stalled_cleanup_is_bounded(monkeypatch):
    client = _client()
    controller, _ = _controller(client)
    await controller.async_discover_capabilities()
    monkeypatch.setattr(controller, "_pause", AsyncMock(return_value=False))
    monkeypatch.setattr(a80, "_GATT_TIMEOUT", 0.02)
    submitted = asyncio.Event()

    async def stall(_char, frame, **_kwargs):
        if frame != codec.LONG_RELEASE:
            submitted.set()
        else:
            await asyncio.Event().wait()

    client.write_gatt_char.side_effect = stall
    recall = asyncio.create_task(controller.preset_memory(1))
    await submitted.wait()
    recall.cancel()
    with pytest.raises(TimeoutError):
        await recall
    assert client.write_gatt_char.await_args.args[1] == codec.LONG_RELEASE


async def test_notification_restart_rehydrates_existing_transport(monkeypatch):
    client = _client()
    controller, coordinator = _controller(client)
    await controller.async_discover_capabilities()
    await controller.start_notify()
    notify, old_receive = client.start_notify.await_args.args
    status = bytearray.fromhex("F2 F2 01 FF 01 02 03 04 40 00 00")
    old_receive(notify, status)
    assert controller.protocol_diagnostics["lamp_on"] is True

    await controller.stop_notify()
    client.stop_notify.assert_awaited_once_with(notify)
    await controller.start_notify()
    monkeypatch.setattr(controller, "_pause", AsyncMock(return_value=False))
    coordinator.cancel_command.set()
    await controller.async_resume_session()
    assert [call.args[1] for call in client.write_gatt_char.await_args_list] == [
        codec.query(b"\x01\x00"),
        codec.query(b"\x08\x00"),
    ]
    old_receive(notify, status)
    assert controller.protocol_diagnostics["lamp_on"] is None
    _, new_receive = client.start_notify.await_args.args
    new_receive(notify, status)
    assert controller.protocol_diagnostics["lamp_on"] is True


async def test_reconnect_selects_and_hydrates_new_route(monkeypatch):
    first = _client("g3", None)
    second = _client("g1", None)
    controller, coordinator = _controller(first)
    monkeypatch.setattr(controller, "_pause", AsyncMock(return_value=False))
    session = SimpleNamespace(async_start_notify=controller.start_notify)
    await controller.async_discover_capabilities()
    await controller.async_on_connect(session)
    first_notify, old_receive = first.start_notify.await_args.args
    first.write_gatt_char.reset_mock()

    controller.on_disconnect()
    coordinator.client = second
    await controller.async_discover_capabilities()
    await controller.async_on_connect(session)
    old_receive(first_notify, bytearray.fromhex("F2F201050A141E2840007E"))

    first.write_gatt_char.assert_not_awaited()
    assert controller.protocol_diagnostics["lamp_on"] is None
    assert second.start_notify.await_args.args[0] is second.services[0].characteristics[1]
    assert [call.args[1].hex() for call in second.write_gatt_char.await_args_list] == [
        "f1f100020100037e", "f1f1000208000a7e",
    ]


@pytest.mark.parametrize("replace_link", [False, True])
async def test_paired_preset_abort_uses_only_original_link(monkeypatch, replace_link):
    client = _client()
    controller, coordinator = _controller(client)
    await controller.async_discover_capabilities()
    context = SimpleNamespace(
        group_id="pair",
        paired_abort_stop=None,
        cleanup_stop_sent=False,
        caller_is_cancelling=None,
    )
    monkeypatch.setattr(a80, "current_command_context", lambda: context)
    await controller.preset_flat()
    assert controller.paired_abort_requires_registered_stop
    replacement = _client()
    if replace_link:
        coordinator.client = replacement
        await controller.async_discover_capabilities()
    await context.paired_abort_stop(context)
    assert [call.args[1] for call in client.write_gatt_char.await_args_list] == [
        codec.preset("flat", codec.BILATERAL),
        *([] if replace_link else [A80_STOP]),
    ]
    replacement.write_gatt_char.assert_not_awaited()


async def test_side_stop_and_confirmed_memory_save_specs():
    from homeassistant.exceptions import ServiceValidationError

    from custom_components.adjustable_bed.card import memory_card

    client = _client()
    controller, _ = _controller(client, model="elite")
    await controller.async_discover_capabilities()
    assert {spec.stop_scope for spec in controller.motor_control_specs} == {"side"}
    specs = controller.controller_button_specs
    assert {spec.key for spec in specs} == controller.replaced_standard_button_keys
    assert len(specs) == 2
    for slot, spec in enumerate(specs, 1):
        assert spec.key == f"program_memory_{slot}"
        assert spec.requires_confirmation and spec.hold is None
        assert spec.card == memory_card(slot, save=True)
        with pytest.raises(ServiceValidationError):
            await spec.press_fn(controller)
        client.write_gatt_char.assert_not_awaited()
        assert spec.confirmed_press_fn is not None
        await spec.confirmed_press_fn(controller)
        assert client.write_gatt_char.await_args.args[1] == codec.memory(
            slot, save=True, payload=codec.BILATERAL
        )
        client.write_gatt_char.reset_mock()


@pytest.mark.parametrize("subscribe", [True, False])
async def test_stalled_notification_io_is_bounded(monkeypatch, subscribe):
    client = _client()
    controller, _ = _controller(client)
    await controller.async_discover_capabilities()
    monkeypatch.setattr(a80, "_GATT_TIMEOUT", 0.02)

    async def stall(*_args):
        await asyncio.Event().wait()

    if subscribe:
        client.start_notify.side_effect = stall
        with pytest.raises(TimeoutError):
            await controller.start_notify()
        await controller.stop_notify()
        client.stop_notify.assert_awaited_once()
    else:
        await controller.start_notify()
        client.stop_notify.side_effect = stall
        with pytest.raises(TimeoutError):
            await controller.stop_notify()


@pytest.fixture
async def sequential_a80(hass, monkeypatch):
    from homeassistant.const import CONF_ADDRESS
    from homeassistant.helpers import device_registry
    from pytest_homeassistant.common import MockConfigEntry

    from custom_components.adjustable_bed import const
    from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
    from custom_components.adjustable_bed.paired_coordinator import PairedBedCoordinator

    children, clients, controllers = {}, {}, {}
    for index, side in enumerate((const.SIDE_LEFT, const.SIDE_RIGHT)):
        entry = MockConfigEntry(
            domain=const.DOMAIN,
            data={
                CONF_ADDRESS: f"AA:BB:CC:DD:EE:0{index}",
                const.CONF_BED_TYPE: const.BED_TYPE_PROGRESSIVE_SLEEP,
            },
        )
        entry.add_to_hass(hass)
        child = children[side] = AdjustableBedCoordinator(hass, entry)
        client = clients[side] = _client()
        controller = controllers[side] = a80.A80Controller(child, model=A80_MODELS["elite"])

        async def connect(child=child, client=client, controller=controller):
            child._client = client
            child._controller = controller
            await controller.async_discover_capabilities()
            return True

        async def disconnect(*_args, child=child, **_kwargs):
            child._client = None

        await connect()
        child.cache_capability_controller()
        await disconnect()
        monkeypatch.setattr(child, "async_connect", AsyncMock(side_effect=connect))
        monkeypatch.setattr(child, "async_disconnect", AsyncMock(side_effect=disconnect))
        monkeypatch.setattr(
            child, "_async_prepare_controller_operation", AsyncMock(return_value=controller)
        )
        monkeypatch.setattr(child, "_reset_disconnect_timer", lambda: None)
    parent_entry = MockConfigEntry(domain=const.DOMAIN, data={const.CONF_PAIR_ID: "a80-test"})
    parent_entry.add_to_hass(hass)
    pair = PairedBedCoordinator(
        hass,
        parent_entry,
        children,
        connection_mode=const.PAIR_CONNECTION_MODE_SEQUENTIAL,
    )
    device_registry.async_get(hass).async_get_or_create(
        config_entry_id=parent_entry.entry_id, identifiers=pair.device_info.identifiers
    )
    return pair, children, clients, controllers


async def test_shared_alarm_service_writes_clock_then_slotted_records(hass, monkeypatch, sequential_a80):
    from homeassistant.exceptions import ServiceValidationError

    from custom_components.adjustable_bed import services
    from custom_components.adjustable_bed.const import DOMAIN
    from custom_components.adjustable_bed.errors import BedNotConnectedError

    _, children, clients, controllers = sequential_a80
    child, client, controller = (group["left"] for group in (children, clients, controllers))
    await child.async_connect()
    await services.async_register_services(hass)
    monkeypatch.setattr(services, "_resolve_sided_targets", lambda *_: ([(child, "both")], []))
    monkeypatch.setattr(a80.dt_util, "now", lambda: datetime(2026, 12, 6, 7, 8, 9))
    pause = AsyncMock(return_value=False)
    monkeypatch.setattr(controller, "_pause", pause)

    async def set_alarm(**data):
        await hass.services.async_call(DOMAIN, "set_alarm", {"device_id": "bed", **data}, blocking=True)

    with pytest.raises(ServiceValidationError) as raised:
        await set_alarm(enabled=False)
    assert raised.value.translation_key == "alarm_slot_required"
    client.write_gatt_char.assert_not_awaited()

    await set_alarm(
        enabled=True, slot=1, time="07:30", weekdays=["monday", "wednesday", "sunday"],
        wake_action="zero_g", head_massage_level=3, foot_massage_level=2, light=True,
    )
    await set_alarm(
        enabled=True, slot=2, time="23:59",
        weekdays=["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"],
        wake_action="memory_2", head_massage_level=3, foot_massage_level=3, light=True,
    )
    await set_alarm(enabled=False, slot=5)
    await set_alarm(enabled=False, slot=1)
    await set_alarm(
        enabled=False, slot=1, time="07:30", wake_action="zero_g",
        head_massage_level=2, foot_massage_level=2, light=True,
    )
    # E09: Enabling the fresh alarm-44 record from the app list changes only
    # enable (00 to 01) and the checksum. Repeat and weekday mask stay zero.
    await set_alarm(
        enabled=True, slot=1, time="07:30", wake_action="zero_g",
        head_massage_level=2, foot_massage_level=2, light=True,
    )

    clock = "F1F15007380C0607070809C07E"
    assert [call.args[1].hex().upper() for call in client.write_gatt_char.await_args_list] == [
        clock, "F1F1510A01010145071E02030201D07E",
        clock, "F1F1510A0201017F173B040303013B7E",
        clock, "F1F1510A05000000000000000000607E",
        clock, "F1F1510A010000000000000000005C7E",
        clock, "F1F1510A01000000071E02020201887E",
        clock, "F1F1510A01010000071E02020201897E",
    ]
    assert [call.args[0] for call in pause.await_args_list] == [1000] * 6

    replacement = _client()

    async def replace_link(_delay, _cancel):
        child._client = replacement
        await controller.async_discover_capabilities()
        return False

    pause.side_effect = replace_link
    client.write_gatt_char.reset_mock()
    with pytest.raises(BedNotConnectedError):
        await set_alarm(enabled=True, slot=1, time="07:30", weekdays=[])
    assert client.write_gatt_char.await_count == 1
    assert client.write_gatt_char.await_args.args[1].hex().upper() == clock
    replacement.write_gatt_char.assert_not_awaited()


def test_progressive_massage_capability_belongs_to_each_paired_receiver():
    from custom_components.adjustable_bed.const import (
        CONF_BED_TYPE,
        CONF_HAS_MASSAGE,
        CONF_PAIR_CHILDREN,
        CONF_SIDE,
    )
    from custom_components.adjustable_bed.pairing import effective_child_data

    left = {CONF_BED_TYPE: "progressive_sleep", CONF_HAS_MASSAGE: True, CONF_SIDE: "left"}
    right = {CONF_BED_TYPE: "progressive_sleep", CONF_HAS_MASSAGE: False, CONF_SIDE: "right"}
    data = {CONF_PAIR_CHILDREN: [left, right]}
    assert effective_child_data(data, "left", {CONF_HAS_MASSAGE: False})[CONF_HAS_MASSAGE]
    assert not effective_child_data(data, "right", {CONF_HAS_MASSAGE: True})[CONF_HAS_MASSAGE]


async def test_sequential_both_flat_aborts_before_disconnect(hass, sequential_a80):
    from custom_components.adjustable_bed.button import BUTTON_DESCRIPTIONS, PairedBedCombinedButton
    from custom_components.adjustable_bed.paired_coordinator import PairedSideError

    pair, children, clients, _controllers = sequential_a80
    frames = []

    async def write(_char, frame, **_kwargs):
        assert children["left"].is_connected
        frames.append(frame)
        if frame != A80_STOP:
            raise TimeoutError

    clients["left"].write_gatt_char.side_effect = write
    description = next(item for item in BUTTON_DESCRIPTIONS if item.key == "preset_flat")
    button = PairedBedCombinedButton(pair, description)
    button.hass = hass
    with pytest.raises(PairedSideError):
        await button.async_press()
    assert frames == [codec.preset("flat", codec.BILATERAL), A80_STOP]
    assert not children["left"].is_connected
    children["right"].async_connect.assert_not_awaited()


@pytest.mark.parametrize("cleanup", ["acknowledged", "delayed_ack", "retry", "retry_fails", "replaced"])
async def test_sequential_cover_stop_while_opposite_axis_moves(
    hass, sequential_a80, cleanup, monkeypatch
):
    from custom_components.adjustable_bed.cover import AdjustableBedCover, _build_cover_description
    from custom_components.adjustable_bed.paired_coordinator import PairedSideError, PairedSideProxy

    pair, children, clients, controllers = sequential_a80
    child, client, controller = children["left"], clients["left"], controllers["left"]
    runtime = PairedSideProxy(pair, child, "left")
    covers = {
        spec.key: AdjustableBedCover(runtime, _build_cover_description(spec))
        for spec in controller.motor_control_specs
    }
    for cover in covers.values():
        cover.hass = hass
        cover.async_write_ha_state = MagicMock()

    moving = asyncio.Event()
    successor = _client()
    fallback_started = asyncio.Event()
    send_stop = child._async_send_stop_command

    async def observe_fallback(*args, **kwargs):
        fallback_started.set()
        await send_stop(*args, **kwargs)

    monkeypatch.setattr(child, "_async_send_stop_command", observe_fallback)
    stops = 0

    async def write(_char, frame, **_kwargs):
        nonlocal stops
        if frame != A80_STOP:
            moving.set()
            return
        assert child._client is client
        stops += 1
        if stops == 1 and cleanup == "delayed_ack":
            await asyncio.wait_for(fallback_started.wait(), 1)
        if stops == 1 and cleanup in {"retry", "retry_fails", "replaced"}:
            if cleanup == "replaced":
                child._client = successor
            raise TimeoutError
        if stops == 2 and cleanup == "retry_fails":
            raise TimeoutError

    client.write_gatt_char.side_effect = write
    motion = asyncio.create_task(covers["back"].async_open_cover())
    await asyncio.wait_for(moving.wait(), 2)
    try:
        if cleanup in {"replaced", "retry_fails"}:
            with pytest.raises(PairedSideError):
                await covers["legs"].async_stop_cover()
        else:
            await covers["legs"].async_stop_cover()
    finally:
        await asyncio.gather(motion, return_exceptions=True)
    if cleanup == "delayed_ack":
        assert fallback_started.is_set()
    assert stops == (2 if cleanup in {"retry", "retry_fails"} else 1)
    successor.write_gatt_char.assert_not_awaited()
    children["right"].async_connect.assert_not_awaited()


async def test_save_confirmation_precedes_command_admission():
    from homeassistant.exceptions import ServiceValidationError

    from custom_components.adjustable_bed.button import ControllerActionButton
    from custom_components.adjustable_bed.card import memory_card

    client = _client()
    controller, _coordinator = _controller(client)
    await controller.async_discover_capabilities()
    runtime = MagicMock(
        capability_controller=controller,
        entity_side=None,
        entity_unique_id=lambda key: f"bed_{key}",
    )

    async def execute(command, **_kwargs):
        await command(controller)

    runtime.async_execute_controller_command = AsyncMock(side_effect=execute)
    for slot, spec in enumerate(controller.controller_button_specs, 1):
        button = ControllerActionButton(runtime, spec)
        assert button.unique_id == f"bed_program_memory_{slot}"
        assert spec.card == memory_card(slot, save=True)
        with pytest.raises(ServiceValidationError):
            await button.async_press()
        runtime.async_execute_controller_command.assert_not_awaited()
        client.write_gatt_char.assert_not_awaited()
        await button.async_press_confirmed(True)
        runtime.async_execute_controller_command.assert_awaited_once()
        assert runtime.async_execute_controller_command.await_args.kwargs == {
            "cancel_running": False,
            "resource": "configuration",
        }
        assert client.write_gatt_char.await_args.args[1] == codec.memory(
            slot, save=True, payload=codec.BILATERAL
        )
        runtime.async_execute_controller_command.reset_mock()
        client.write_gatt_char.reset_mock()
