"""Signed vectors and same-link admission for swissflex and rummel remote."""

from __future__ import annotations

import asyncio
import logging
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from bleak.exc import BleakError
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr

from custom_components.adjustable_bed import binary_sensor, button, const, cover
from custom_components.adjustable_bed.beds.okin_gateway_apps import (
    OkinGatewayAppController,
    select_roles,
)
from custom_components.adjustable_bed.codec.okin_nframe import gateway_frame
from custom_components.adjustable_bed.command_scheduler import (
    _CURRENT_COMMAND_CONTEXT,
    CommandContext,
    CommandKind,
)
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import get_bed_type_options
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.profiles import okin_gateway_apps as p
from custom_components.adjustable_bed.services import async_register_services
from scripts.wire_snapshot import FakeClock, virtual_time
from tests.test_jd_jingzao import bluez_transport as bluez_transport
from tests.test_okin_family_flow import ADDRESS, entry_for, finish_check
from tests.test_vibradorm_family_flow import bluetooth_patches

SWISS = const.BED_TYPE_SWISSFLEX
RUMMEL = const.BED_TYPE_RUMMEL_REMOTE
IDLE = bytes.fromhex("E5FE160000000006")
ARM = bytes.fromhex("E5FE160001000005")
MOTION = tuple(bytes.fromhex(frame) for frame in (
    "E5FE160000000105", "E5FE160000000204", "E5FE160000000402", "E5FE1600000008FE",
    "E5FE1600000010F6", "E5FE1600000020E6", "E5FE1600000040C6", "E5FE160000008086",
))
MEMORY = tuple(bytes.fromhex(frame) for frame in (
    "E5FE1600001000F6", "E5FE1600002000E6", "E5FE1600004000C6", "E5FE160000800086",
))
ICONS = tuple(bytes.fromhex(frame) for frame in (
    "E5FE160000010005", "E5FE160000020004", "E5FE160002000004", "E5FE1608000000FE",
))
NARROW = (bytes.fromhex("E5FE1600000015F1"), bytes.fromhex("E5FE160000002ADC"))
WIDE = (bytes.fromhex("E5FE1600000055B1"), bytes.fromhex("E5FE16000000AA5C"))


def make_client(*, write=("write",), feedback=("notify",)):
    info = [
        SimpleNamespace(uuid=uuid, properties=["read"], handle=handle)
        for handle, uuid in enumerate(p.INFO_ROLES, 1)
    ]
    tx = SimpleNamespace(uuid=p.WRITE_UUID, properties=list(write), handle=10)
    rx = SimpleNamespace(uuid=p.FEEDBACK_UUID, properties=list(feedback), handle=20)
    # Separate service instances deliberately have no assumed UUID.
    client = SimpleNamespace(
        address=ADDRESS, is_connected=True,
        services=[
            SimpleNamespace(characteristics=[tx]),
            SimpleNamespace(characteristics=[rx]),
            SimpleNamespace(characteristics=info),
        ],
        read_gatt_char=AsyncMock(return_value=b"Receiver"),
        start_notify=AsyncMock(), stop_notify=AsyncMock(), write_gatt_char=AsyncMock(),
    )

    async def disconnect():
        client.is_connected = False

    client.disconnect = AsyncMock(side_effect=disconnect)
    return client


def session(client):
    return SimpleNamespace(
        client=client, address=client.address, is_current=lambda: client.is_connected,
        store_device_info=lambda *_: None,
    )


def frames(client):
    return [call.args[1] for call in client.write_gatt_char.await_args_list]


@pytest.mark.parametrize(
    ("app", "layout", "motor_names", "slots", "combined"),
    [
        (p.SWISSFLEX, "81", ("back", "legs"), 4, NARROW),
        (p.SWISSFLEX, "82", ("back", "legs", "head"), 4, NARROW),
        (p.SWISSFLEX, "83", ("back", "legs", "feet"), 4, WIDE),
        (p.SWISSFLEX, "84", ("back", "legs", "head", "feet"), 4, WIDE),
        (p.RUMMEL_REMOTE, "typ2", ("back", "legs"), 2, WIDE),
        (p.RUMMEL_REMOTE, "typ3", ("back", "legs", "feet"), 3, WIDE),
        (p.RUMMEL_REMOTE, "typ4", ("back", "legs", "head", "feet"), 3, WIDE),
    ],
)
async def test_signed_layout_and_literals(app, layout, motor_names, slots, combined):
    client = make_client()
    coordinator = SimpleNamespace(
        address=ADDRESS, client=client, name="Bed", cancel_command=asyncio.Event(), record_command_trace=lambda **_: None,
        handle_controller_state_updates=lambda *_: None,
    )
    controller = OkinGatewayAppController(coordinator, app, app.layouts[layout], ADDRESS)
    assert tuple(spec.key for spec in controller.motor_control_specs) == (*motor_names, "combined")
    assert controller.memory_slot_count == slots
    saves = [spec for spec in controller.controller_button_specs if spec.key.startswith("program_memory_")]
    assert len(saves) == slots
    assert all(spec.enforce_confirmation and spec.hold is None for spec in saves)
    for i, motor in enumerate(("back", "legs", "head", "feet")):
        assert tuple(map(gateway_frame, app.motion_keys[motor])) == MOTION[2 * i:2 * i + 2]
        assert (f"{motor}_up" in controller.held_control_options) is (motor in motor_names)
    assert tuple(map(gateway_frame, app.layouts[layout].combined)) == combined
    assert tuple(map(gateway_frame, app.memory_keys)) == MEMORY[:len(app.memory_keys)]
    assert tuple(gateway_frame(app.icon_keys[i]) for i in (13, 14, 20, 25)) == ICONS
    assert gateway_frame(0) == IDLE
    assert gateway_frame(p.ARM_MASK) == ARM
    with virtual_time(FakeClock()):
        await controller.async_on_connect(session(client))
        with pytest.raises(ServiceValidationError):
            await controller.program_memory(1)
        with pytest.raises(ServiceValidationError):
            await controller.program_memory_confirmed(slots + 1)
        assert frames(client) == []
        for i, recall in enumerate(MEMORY[:slots], 1):
            client.write_gatt_char.reset_mock()
            await controller.program_memory_confirmed(i)
            assert frames(client) == [ARM] * 9 + [recall] * 5


@pytest.mark.parametrize(("bed_type", "layout", "slots"), [(SWISS, "81", 4), (RUMMEL, "typ2", 2)])
@pytest.mark.parametrize("entry_point", ["button", "service"])
async def test_memory_recall_through_home_assistant(hass, bed_type, layout, slots, entry_point):
    entry = entry_for(hass, {
        const.CONF_BED_TYPE: bed_type,
        const.CONF_PROTOCOL_VARIANT: layout,
        const.CONF_OKIN_GATEWAY_RECEIVER: p.receiver_confirmation(bed_type, layout, ADDRESS),
        const.CONF_CONNECTION_MODE: "always",
    })
    coordinator = AdjustableBedCoordinator(hass, entry)
    client = make_client()
    coordinator._client = client
    coordinator._link_ready = True
    controller = await create_controller(coordinator, bed_type, layout, client)
    assert isinstance(controller, OkinGatewayAppController)
    coordinator._controller = controller
    await controller.async_on_connect(session(client))
    hass.data.setdefault(const.DOMAIN, {})[entry.entry_id] = coordinator

    try:
        if entry_point == "button":
            entities = []
            await button.async_setup_entry(hass, entry, entities.extend)
            recalls = {
                entity.entity_description.key: entity
                for entity in entities
                if isinstance(entity, button.AdjustableBedButton)
                and entity.entity_description.memory_slot is not None
            }
            assert set(recalls) == {f"preset_memory_{slot}" for slot in range(1, slots + 1)}

            async def recall(slot):
                entity = recalls[f"preset_memory_{slot}"]
                entity.hass = hass
                await entity.async_press()
        else:
            await async_register_services(hass)
            entry._async_set_state(hass, ConfigEntryState.LOADED, None)
            device = dr.async_get(hass).async_get_or_create(
                config_entry_id=entry.entry_id, identifiers={(const.DOMAIN, ADDRESS)},
            )

            async def recall(slot):
                await hass.services.async_call(
                    const.DOMAIN, "goto_preset", {"device_id": device.id, "preset": slot}, blocking=True,
                )

        with virtual_time(FakeClock()):
            for slot in range(1, slots + 1):
                client.write_gatt_char.reset_mock()
                await recall(slot)
                assert frames(client) == [MEMORY[slot - 1]] * 12 + [IDLE] * 12
    finally:
        await coordinator.async_shutdown()


async def test_four_refresh_tap_does_not_admit_a_fifth_at_the_deadline():
    client = make_client()
    coordinator = SimpleNamespace(
        address=ADDRESS, client=client, motor_pulse_count=4, cancel_command=asyncio.Event(),
        record_command_trace=lambda **_: None,
        handle_controller_state_updates=lambda *_: None,
    )
    app = p.RUMMEL_REMOTE
    controller = OkinGatewayAppController(coordinator, app, app.layouts["typ2"], ADDRESS)
    clock = FakeClock()
    clock.advance_to(0.06)  # Four 90 ms additions land just below start + 360 ms.
    with virtual_time(clock):
        await controller.async_on_connect(session(client))
        await controller.move_legs_up()
    assert frames(client) == [MOTION[2]] * 4 + [IDLE] * 12


@pytest.fixture
def gateway_link():
    def build(app):
        client = make_client()
        coordinator = SimpleNamespace(
            address=ADDRESS, client=client, cancel_command=asyncio.Event(),
            record_command_trace=lambda **_: None,
            handle_controller_state_updates=lambda *_: None,
        )
        controller = OkinGatewayAppController(
            coordinator, app, next(iter(app.layouts.values())), ADDRESS,
        )
        return controller, client, coordinator.cancel_command

    return build


@pytest.mark.parametrize("app", [p.SWISSFLEX, p.RUMMEL_REMOTE])
async def test_accessory_taps_use_the_signed_keys_and_neutral_on_the_qualified_link(gateway_link, app):
    controller, client, _ = gateway_link(app)
    with virtual_time(FakeClock()):
        await controller.async_on_connect(session(client))
        assert frames(client) == []
        await controller.lights_toggle()
        assert frames(client) == [ICONS[2]] + [IDLE] * 12
        for key, expected in (
            ("toggle_sync", ICONS[0]), ("toggle_outlet", ICONS[1]), ("toggle_child_lock", ICONS[3]),
        ):
            client.write_gatt_char.reset_mock()
            spec = next(spec for spec in controller.controller_button_specs if spec.key == key)
            assert not spec.entity_registry_enabled_default
            assert spec.hold is None
            await spec.press_fn(controller)
            assert frames(client) == [expected] + [IDLE] * 12


@pytest.mark.parametrize("app", [p.SWISSFLEX, p.RUMMEL_REMOTE])
async def test_transient_release_error_keeps_the_remaining_attempts(gateway_link, app):
    controller, client, _ = gateway_link(app)

    async def write(_, frame, **_kwargs):
        if frame == IDLE and frames(client).count(IDLE) == 1:
            raise BleakError("first neutral rejected")

    client.write_gatt_char.side_effect = write
    with virtual_time(FakeClock()):
        await controller.async_on_connect(session(client))
        await controller.hold_control("back_up", 90)
        assert frames(client) == [MOTION[0]] + [IDLE] * 12


@pytest.mark.parametrize("app", [p.SWISSFLEX, p.RUMMEL_REMOTE])
async def test_bluez_release_timeout_keeps_the_remaining_attempts(gateway_link, bluez_transport, app):
    controller, client, _ = gateway_link(app)
    sent = []

    async def write(message):
        frame = bytes(message.body[0])
        sent.append(frame)
        if frame == IDLE and sent.count(IDLE) == 1:
            await asyncio.Event().wait()
        return bluez_transport.ok

    bluez_transport.attach(client, client.services[0].characteristics[0], AsyncMock(side_effect=write))
    with virtual_time(FakeClock()):
        await controller.async_on_connect(session(client))
        await controller.hold_control("back_up", 90)
    assert sent == [MOTION[0]] + [IDLE] * 12
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("app", [p.SWISSFLEX, p.RUMMEL_REMOTE])
async def test_interrupted_save_releases_after_a_slot_submission(gateway_link, app):
    controller, client, cancel = gateway_link(app)

    async def write(_, frame, **_kwargs):
        if frame == MEMORY[0]:
            cancel.set()

    client.write_gatt_char.side_effect = write
    with virtual_time(FakeClock()):
        await controller.async_on_connect(session(client))
        await controller.program_memory_confirmed(1)
        assert frames(client) == [ARM] * 9 + [MEMORY[0]] + [IDLE] * 12


async def test_failed_unsubscribe_retires_callback_and_resubscribes(gateway_link):
    controller, client, _ = gateway_link(p.SWISSFLEX)
    await controller.async_on_connect(session(client))
    target, old = client.start_notify.await_args.args
    red_lock = bytearray.fromhex("e3fe0604000000")
    old(target, red_lock)
    assert controller.protocol_diagnostics["app_indicators"] == {"child_lock": "red"}
    client.stop_notify.side_effect = BleakError("CCCD disable failed")
    with pytest.raises(BleakError, match="CCCD disable failed"):
        await controller.stop_notify()
    await controller.start_notify()
    assert client.start_notify.await_count == 2
    old(target, red_lock)
    assert controller.protocol_diagnostics["app_indicators"] == {}
    target, current = client.start_notify.await_args.args
    current(target, red_lock)
    assert controller.protocol_diagnostics["app_indicators"] == {"child_lock": "red"}


def test_signed_swissflex_offline_lifecycle_cases():
    app = p.SWISSFLEX
    assert app.shortcut_no_release == 130000
    assert app.icon_keys[13] == app.icon_keys[130000]
    assert p.RUMMEL_REMOTE.shortcut_no_release is None
    assert 130000 not in p.RUMMEL_REMOTE.icon_keys
    # The Android composition and automatic startup vectors are offline evidence.
    back, legs = (app.motion_keys[motor][0] for motor in ("back", "legs"))
    assert gateway_frame(back | legs) == bytes.fromhex("E5FE160000000501")
    assert gateway_frame((back | legs) & ~back) == MOTION[2]
    assert gateway_frame(app.icon_keys[25]) * 10 + gateway_frame(0) * 5 == ICONS[-1] * 10 + IDLE * 5


@pytest.mark.parametrize("app", [p.SWISSFLEX, p.RUMMEL_REMOTE])
async def test_startup_lock_burst_runs_only_for_swissflex(gateway_link, app):
    controller, client, _ = gateway_link(app)
    connection = session(client)
    observed = []

    async def write(_char, frame, *, response):
        assert response
        observed.append((asyncio.get_running_loop().time(), frame))

    client.write_gatt_char.side_effect = write
    with virtual_time(FakeClock()):
        await controller.async_on_connect(connection)
        start = asyncio.get_running_loop().time()
        await controller.async_after_connect(connection)
    expected = [ICONS[-1]] * 10 + [IDLE] * 5 if app is p.SWISSFLEX else []
    assert [(round((at - start) * 1000), frame) for at, frame in observed] == [
        (1710 + index * 90, frame) for index, frame in enumerate(expected)
    ]


async def test_sync_shortcut_holds_without_the_main_syncs_idle_burst(gateway_link):
    controller, client, _ = gateway_link(p.SWISSFLEX)
    with virtual_time(FakeClock()):
        await controller.async_on_connect(session(client))
        shortcut = next(spec for spec in controller.controller_button_specs if spec.key == "sync_shortcut")
        assert shortcut.hold is not None
        await controller.hold_control(shortcut.hold.control, 250)
    assert frames(client) == [ICONS[0]] * 3


async def test_expiring_connecting_hold_does_not_interrupt_swissflex_startup(gateway_link):
    controller, client, cancel = gateway_link(p.SWISSFLEX)
    connection = session(client)
    with virtual_time(FakeClock()):
        loop = asyncio.get_running_loop()
        context = CommandContext(
            scheduler_token=object(), cancel_event=cancel, admitted_stop_epoch=0,
            intent_id="hold-opening-connection", kind=CommandKind.HOLD, group_id=None,
            resources=frozenset({"motor:back"}), hold_deadline=loop.time() + 0.1,
        )
        loop.call_later(0.1, cancel.set)
        with _CURRENT_COMMAND_CONTEXT.set(context):
            await controller.async_on_connect(connection)
            await controller.async_after_connect(connection)
    assert cancel.is_set()
    assert frames(client) == [ICONS[-1]] * 10 + [IDLE] * 5
    assert context.frames_written == 0


@pytest.mark.parametrize("bad", ["peer", "duplicate_tx", "duplicate_rx", "missing", "mode", "indicate"])
def test_only_unambiguous_exact_roles(bad):
    client = make_client()
    if bad == "peer":
        client.address = "AA:BB:CC:DD:EE:10"
    elif bad == "duplicate_tx":
        client.services[-1].characteristics.append(
            SimpleNamespace(uuid=p.WRITE_UUID, properties=["read"], handle=100)
        )
    elif bad == "duplicate_rx":
        client.services[-1].characteristics.append(
            SimpleNamespace(uuid=p.FEEDBACK_UUID, properties=["notify"], handle=100)
        )
    elif bad == "missing":
        client.services.pop(1)
    elif bad == "mode":
        client.services[0].characteristics[0].properties.append("write-without-response")
    else:
        client.services[1].characteristics[0].properties.append("indicate")
    with pytest.raises(BedNotConnectedError):
        select_roles(client, ADDRESS, p.RUMMEL_REMOTE)
    client.write_gatt_char.assert_not_called()


@pytest.mark.parametrize(("write", "response"), [("write", True), ("write-without-response", False)])
@pytest.mark.parametrize("app", [p.SWISSFLEX, p.RUMMEL_REMOTE])
async def test_read_then_notify_and_session_local_icon_feedback(app, write, response):
    client = make_client(write=(write,))
    order = []
    client.read_gatt_char.side_effect = lambda char: order.append(char.uuid) or b"Receiver"
    client.start_notify.side_effect = lambda char, _: order.append(char.uuid)
    coordinator = SimpleNamespace(
        address=ADDRESS, client=client, name="Bed", cancel_command=asyncio.Event(), record_command_trace=lambda **_: None,
        handle_controller_state_updates=lambda *_: None,
    )
    controller = OkinGatewayAppController(coordinator, app, next(iter(app.layouts.values())), ADDRESS)
    assert select_roles(client, ADDRESS, app).response is response
    await controller.async_on_connect(session(client))
    assert order == [next(iter(p.INFO_ROLES)), *p.INFO_ROLES, p.FEEDBACK_UUID]
    client.write_gatt_char.assert_not_called()

    target, notify = client.start_notify.await_args.args
    notify(target, bytearray.fromhex("e3fe0604000000"))
    if app is p.SWISSFLEX:
        with pytest.raises(ServiceValidationError, match="lock indicator"):
            await controller.program_memory_confirmed(1)
    else:
        with virtual_time(FakeClock()):
            await controller.program_memory_confirmed(1)
        assert frames(client) == [ARM] * 9 + [MEMORY[0]] * 5
    lock_icon = "child_lock" if app is p.SWISSFLEX else "lock"
    for suffix, label in (
        ("00020000", "light"), ("10000000", "sync"),
        ("00000200", "plug"), ("04000000", lock_icon),
    ):
        for code, appearance in (("06", "red"), ("07", "normal")):
            notify(target, bytearray.fromhex(f"e3fe{code}{suffix}00"))
            assert controller.protocol_diagnostics["app_indicators"][label] == appearance
    notify(SimpleNamespace(uuid=p.FEEDBACK_UUID, handle=99), bytearray.fromhex("e3fe0600020000"))
    notify(target, bytearray.fromhex("e3fe06000200"))
    notify(target, bytearray.fromhex("e3fe0600020001"))
    assert controller.protocol_diagnostics["app_indicators"]["light"] == "normal"
    fresh = make_client()
    coordinator.client = fresh
    await controller.async_on_connect(session(fresh))
    notify(target, bytearray.fromhex("e3fe0600020000"))
    assert controller.protocol_diagnostics["app_indicators"] == {}


@pytest.mark.parametrize(
    "ending", ["scheduler_stop", "replacement_link", "release_while_queued", "program_stop"]
)
async def test_scheduler_settles_admitted_hold_on_its_own_link(hass, monkeypatch, ending):
    entry = entry_for(hass, {
        const.CONF_BED_TYPE: SWISS, const.CONF_PROTOCOL_VARIANT: "81",
        const.CONF_OKIN_GATEWAY_RECEIVER: p.receiver_confirmation(SWISS, "81", ADDRESS),
        const.CONF_DISABLE_ANGLE_SENSING: True,
    })
    coordinator = AdjustableBedCoordinator(hass, entry)
    client, replacement = make_client(), make_client()
    coordinator._client = client
    controller = await create_controller(coordinator, SWISS, "81", client)
    coordinator._controller = controller
    coordinator._link_ready = True
    await controller.async_on_connect(session(client))
    monkeypatch.setattr(coordinator, "async_ensure_connected", AsyncMock(return_value=True))
    sent, finish = asyncio.Event(), asyncio.Event()

    async def slow_write(_, data, **kwargs):
        if data in (MOTION[0], ARM):
            sent.set()
            await finish.wait()

    client.write_gatt_char.side_effect = slow_write

    async def move():
        await coordinator.async_execute_controller_command(
            lambda c: c.hold_control("back_up", 5000), resource="*",
        )

    try:
        with virtual_time(FakeClock()):
            if ending == "program_stop":
                task = asyncio.create_task(coordinator.async_execute_controller_command(
                    lambda c: c.program_memory_confirmed(1), resource="configuration",
                    cancel_running=False,
                ))
                await sent.wait()
                stop = asyncio.create_task(coordinator.async_stop_command())
                await asyncio.sleep(0)
                finish.set()
                await task
                await stop
                assert frames(client) == [ARM, IDLE]
                return
            if ending == "release_while_queued":
                async with controller._ble_lock:
                    task = asyncio.create_task(move())
                    while coordinator.command_scheduler.active is None:
                        await asyncio.sleep(0)
                    stop = asyncio.create_task(coordinator.async_stop_command())
                    await asyncio.sleep(0)
                await task
                await stop
                assert frames(client) in ([], [IDLE])
                return
            task = asyncio.create_task(move())
            await sent.wait()
            if ending == "scheduler_stop":
                queued = asyncio.create_task(coordinator.async_execute_controller_command(
                    lambda c: c.hold_control("legs_up", 5000), cancel_running=False,
                ))
                await asyncio.sleep(0)
                stop = asyncio.create_task(coordinator.async_stop_command())
                await asyncio.sleep(0)
                assert not stop.done()
                finish.set()
                await task
                await queued
                await stop
                assert frames(client) == [MOTION[0], *([IDLE] * 12)]
            else:
                client.is_connected = False
                controller.on_disconnect()
                coordinator._client = replacement
                finish.set()
                await controller.async_on_connect(session(replacement))
                with pytest.raises(BedNotConnectedError):
                    await task
                assert frames(client) == [MOTION[0]]
                assert frames(replacement) == []
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize(("bed_type", "layout"), [(SWISS, "82"), (RUMMEL, "typ3")])
@pytest.mark.parametrize("valid", [True, False])
async def test_manual_owner_confirmation_then_read_only_role_verification(
    hass, enable_custom_integrations, bed_type, layout, valid,
):
    client = make_client(write=("write",) if valid else ("read",))
    manager = hass.config_entries.flow
    with ExitStack() as stack:
        establish = bluetooth_patches(stack, client)
        result = await manager.async_init(const.DOMAIN, context={"source": "user"})
        flow_id = result["flow_id"]
        result = await manager.async_configure(flow_id, {CONF_ADDRESS: "select_by_app"})
        result = await manager.async_configure(flow_id, {const.CONF_BED_TYPE: p.PROFILES[bed_type].name})
        assert result["step_id"] == "manual_entry"
        result = await manager.async_configure(flow_id, {CONF_ADDRESS: ADDRESS})
        assert result["step_id"] == "profile_questions"
        result = await manager.async_configure(flow_id, {const.CONF_PROTOCOL_VARIANT: layout})
        assert result["step_id"] == "finish_settings"
        result = await manager.async_configure(flow_id, {CONF_NAME: "Bed"})
        assert result["step_id"] == "okin_gateway_confirm"
        assert result["description_placeholders"]["address"] == ADDRESS
        result = await manager.async_configure(flow_id, {"confirm": False})
        assert result["errors"] == {"confirm": "okin_gateway_confirmation_required"}
        establish.assert_not_awaited()
        result = await manager.async_configure(flow_id, {"confirm": True})
        result = await finish_check(hass, result)
        assert establish.await_args.kwargs["use_services_cache"] is False
        client.write_gatt_char.assert_not_called()
        client.start_notify.assert_not_called()
        client.read_gatt_char.assert_not_called()
        assert result["step_id"] == "verify_connection"
        if valid:
            result = await manager.async_configure(flow_id, {})
            assert result["type"] == FlowResultType.CREATE_ENTRY
            assert result["data"][const.CONF_OKIN_GATEWAY_RECEIVER] == p.receiver_confirmation(
                bed_type, layout, ADDRESS,
            )
        else:
            assert result["type"] is FlowResultType.FORM
            assert set(result["data_schema"].schema["action"].config["options"]) == {"retry", "change_app"}
            manager.async_abort(flow_id)


async def load_receiver(hass, bed_type, layout, client):
    """Set up one connected gateway receiver whose actions Home Assistant can call."""
    entry = entry_for(hass, {
        const.CONF_BED_TYPE: bed_type,
        const.CONF_PROTOCOL_VARIANT: layout,
        const.CONF_OKIN_GATEWAY_RECEIVER: p.receiver_confirmation(bed_type, layout, ADDRESS),
        const.CONF_CONNECTION_MODE: "always",
    })
    coordinator = AdjustableBedCoordinator(hass, entry)
    coordinator._client = client
    coordinator._link_ready = True
    controller = await create_controller(coordinator, bed_type, layout, client)
    coordinator._controller = controller
    await controller.async_on_connect(session(client))
    hass.data.setdefault(const.DOMAIN, {})[entry.entry_id] = coordinator
    await async_register_services(hass)
    entry._async_set_state(hass, ConfigEntryState.LOADED, None)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(const.DOMAIN, ADDRESS)},
    )
    return coordinator, device.id


@pytest.mark.parametrize(("bed_type", "layout"), [(SWISS, "81"), (RUMMEL, "typ2")])
@pytest.mark.parametrize(("modes", "response"), [(["write"], True), (["write-without-response"], False)])
async def test_rename_writes_the_trimmed_name_to_the_name_characteristic(
    hass, caplog, bed_type, layout, modes, response,
):
    client = make_client()
    writer = SimpleNamespace(uuid=p.NAME_WRITE, properties=modes, handle=30)
    client.services.append(SimpleNamespace(characteristics=[writer]))
    coordinator, device_id = await load_receiver(hass, bed_type, layout, client)

    async def rename(name):
        client.write_gatt_char.reset_mock()
        await hass.services.async_call(
            const.DOMAIN, "rename", {"device_id": device_id, "name": name}, blocking=True,
        )
        return [(call.args, call.kwargs) for call in client.write_gatt_char.await_args_list]

    try:
        with caplog.at_level(logging.DEBUG, logger="custom_components.adjustable_bed"):
            assert await rename(" Schlafzimmer\t") == [((writer, b"Schlafzimmer"), {"response": response})]
        # The typed name stays out of logs and support bundles.
        assert "Schlafzimmer" not in caplog.text and b"Schlafzimmer".hex() not in caplog.text
        assert coordinator.command_trace[-1]["payload"] == {"redacted": True, "length": 12, "command": "rename"}
        # Thirty UTF-16 units, so an emoji counts twice.
        assert await rename("Bett " + "😴" * 12 + "!") == [
            ((writer, ("Bett " + "😴" * 12 + "!").encode()), {"response": response}),
        ]
        for name in (" \n ", "x" * 31, "Bett " + "😴" * 13):
            with pytest.raises(ServiceValidationError):
                await rename(name)
            client.write_gatt_char.assert_not_called()
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize("modes", [None, ["read"]])
async def test_rename_is_refused_without_a_writable_name_characteristic(hass, modes):
    client = make_client()
    if modes is not None:
        writer = SimpleNamespace(uuid=p.NAME_WRITE, properties=modes, handle=30)
        client.services.append(SimpleNamespace(characteristics=[writer]))
    coordinator, device_id = await load_receiver(hass, SWISS, "81", client)
    try:
        with pytest.raises(ServiceValidationError):
            await hass.services.async_call(
                const.DOMAIN, "rename", {"device_id": device_id, "name": "Bett"}, blocking=True,
            )
        client.write_gatt_char.assert_not_called()
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize("layout", ["81", "82", "83", "84"])
async def test_grand_luxe_shares_the_swissflex_row_and_reports_its_states(hass, layout):
    """Grand Luxe 1.0 is the swissflex app under another name."""
    labels = {row["value"]: row["label"] for row in get_bed_type_options()}
    assert "Swissflex" in labels[SWISS] and "Grand Luxe" in labels[SWISS]
    client = make_client()
    coordinator, _device = await load_receiver(hass, SWISS, layout, client)
    try:
        entities = []
        await binary_sensor.async_setup_entry(hass, coordinator.entry, entities.extend)
        states = {
            key: next(e for e in entities if e.unique_id == f"{ADDRESS}_okin_gateway_{key}")
            for key in ("light", "sync", "plug", "child_lock")
        }
        assert all(sensor.is_on is None for sensor in states.values())
        target, notify = client.start_notify.await_args.args
        # A309's eight parser vectors, V24 to V31.
        for key, bits in (
            ("light", "00020000"), ("sync", "10000000"), ("plug", "00000200"), ("child_lock", "04000000"),
        ):
            for code, on in (("06", True), ("07", False)):
                notify(target, bytearray.fromhex(f"0000{code}{bits}00"))
                assert states[key].is_on is on
    finally:
        await coordinator.async_shutdown()


def test_a_writer_with_both_modes_follows_the_android_default():
    client = make_client(write=("write", "write-without-response"))
    assert select_roles(client, ADDRESS, p.SWISSFLEX).response is False
    client = make_client(write=("read",))
    with pytest.raises(BedNotConnectedError):
        select_roles(client, ADDRESS, p.SWISSFLEX)


async def overlapping_holds(hass, client, device_id, second):
    """Hold back up, add another motor, let back go first and return the frames."""

    async def call(service, **data):
        await hass.services.async_call(
            const.DOMAIN, service, {"device_id": [device_id], "hold_generation": 1, **data}, blocking=True,
        )

    async def hold(control):
        await call("hold_control", control=control, duration=0.7, hold_owner=control)

    client.write_gatt_char.reset_mock()
    with virtual_time(FakeClock()):
        first = asyncio.create_task(hold("back_up"))
        await asyncio.sleep(0.2)
        other = asyncio.create_task(hold(second))
        await asyncio.sleep(0.2)
        await call("stop_all", hold_owner="back_up")
        await first
        assert not other.done()
        await asyncio.sleep(0.2)
        await call("stop_all", hold_owner=second)
        await other
    return frames(client)


def runs(writes):
    """Collapse repeated frames: (frame, count) in the order sent."""
    result = []
    for frame in writes:
        if result and result[-1][0] == frame:
            result[-1][1] += 1
        else:
            result.append([frame, 1])
    return [tuple(run) for run in result]


@pytest.mark.parametrize(("bed_type", "layout", "second", "chord", "alone"), [
    (SWISS, "81", "legs_up", "e5fe160000000501", MOTION[2]),
    (SWISS, "82", "head_down", "e5fe1600000021e5", MOTION[5]),
    (SWISS, "84", "feet_up", "e5fe1600000041c5", MOTION[6]),
    (RUMMEL, "typ2", "legs_up", "e5fe160000000501", MOTION[2]),
    (RUMMEL, "typ4", "feet_up", "e5fe1600000041c5", MOTION[6]),
])
async def test_buttons_held_together_share_one_frame(hass, bed_type, layout, second, chord, alone):
    client = make_client()
    coordinator, device_id = await load_receiver(hass, bed_type, layout, client)
    try:
        sent = runs(await overlapping_holds(hass, client, device_id, second))
    finally:
        await coordinator.async_shutdown()
    assert [frame for frame, _ in sent] == [MOTION[0], bytes.fromhex(chord), alone, IDLE]
    assert sent[-1] == (IDLE, 12)


async def test_stopping_one_cover_leaves_the_other_section_moving(hass):
    client = make_client()
    coordinator, device_id = await load_receiver(hass, SWISS, "81", client)
    covers = []
    await cover.async_setup_entry(hass, coordinator.entry, covers.extend)
    back = next(entity for entity in covers if entity.entity_description.key == "back")
    back.hass, back.async_write_ha_state = hass, lambda: None

    async def hold(control, duration):
        await hass.services.async_call(const.DOMAIN, "hold_control", {
            "device_id": [device_id], "control": control, "duration": duration,
        }, blocking=True)

    try:
        with virtual_time(FakeClock()):
            holds = [asyncio.create_task(hold(control, 2)) for control in ("back_up", "legs_up")]
            await asyncio.sleep(0.3)
            before = len(frames(client))
            await back.async_stop_cover()
            await asyncio.gather(*holds)
        after = runs(frames(client)[before:])
        # The legs alone until their own two seconds end, then one release.
        assert [frame for frame, _ in after] == [MOTION[2], IDLE]
        assert after[0][1] > 10 and after[1][1] == 12

        # Layout 81 shows no head section, so holding it is refused.
        client.write_gatt_char.reset_mock()
        with pytest.raises(ServiceValidationError):
            await hold("head_up", 1)
        client.write_gatt_char.assert_not_awaited()
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize("app", p.PROFILES.values(), ids=p.PROFILES)
def test_combined_movement_never_overlaps_its_own_motors(gateway_link, app):
    controller, _client, _cancel = gateway_link(app)
    resources = {spec.key: spec.scheduler_resource for spec in controller.motor_control_specs}
    assert resources.pop("combined") == "*"
    assert resources == {motor: f"motor:{motor}" for motor in resources}
    assert controller.execution.concurrent == set(resources.values())
