"""Best Mattress live actions validate every selected receiver before writing."""

import asyncio
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from bleak import BleakClient
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed.const import (
    CONF_PAIR_CHILDREN,
    CONF_PAIR_ID,
    CONF_PAIR_MEMBER_ADDRESSES,
    CONF_PAIR_MODE,
    CONF_SIDE,
    DOMAIN,
    PAIR_CONNECTION_MODE_CONCURRENT,
    PAIR_CONNECTION_MODE_SEQUENTIAL,
    PAIR_MODE_SEPARATE_ADDRESS,
    SIDE_BOTH,
    SIDE_LEFT,
    SIDE_RIGHT,
)
from custom_components.adjustable_bed.paired_topology import PairedSideError
from custom_components.adjustable_bed.profiles import best_mattress
from custom_components.adjustable_bed.runtime_data import loaded_runtime
from tests.error_helpers import raises_key
from tests.hold_lease_wire import virtual_clock
from tests.pair_mode import CONF_PAIR_CONNECTION_MODE
from tests.test_best_mattress_power import (
    _PROBES,
    BED,
    W1,
    W1_NOTIFY,
    W1_WRITE,
    _checked,
    gatt,
)
from tests.test_richmat_classic_transport import Services, channel

_ADDRESSES = ("AA:BB:CC:DD:EE:FF", "AA:BB:CC:DD:EE:FE")
_THIRD_ADDRESS = "AA:BB:CC:DD:EE:FD"
_PAIR_ID = "best-mattress-timed-move"
_PILLOW = bytes.fromhex("6e01003fae")
_PILLOW_DOWN = bytes.fromhex("6e010040af")
_BACK = bytes.fromhex("6e01002493")
_STOP = bytes.fromhex("6e01006edd")
_FLAT = bytes.fromhex("6e010031a0")
_CANCEL_ALARM_FIRST = bytes.fromhex("6e05000073")
_CANCEL_ALARM_SECOND = bytes.fromhex("6e06000074")


class Receiver:
    def __init__(self, version: int | None) -> None:
        writer = channel(W1_WRITE, "write")
        self.notifier = channel(W1_NOTIFY, "notify")
        roles = [writer, self.notifier] if version is not None else [writer]
        self.client = MagicMock(spec=BleakClient, is_connected=False, mtu_size=23)
        self.client.services = Services([gatt(W1, *roles)])
        self.client.start_notify.side_effect = self.subscribe
        self.client.write_gatt_char.side_effect = self.write
        self.client.disconnect.side_effect = self.disconnect
        self.version = version
        self.notify = None
        self.disconnected = None
        self.version_requested = asyncio.Event()
        self.version_gate: asyncio.Event | None = None
        self.moving = asyncio.Event()

    async def disconnect(self):
        self.client.is_connected = False

    def drop(self):
        assert self.disconnected is not None
        self.client.is_connected = False
        self.disconnected(self.client)

    async def subscribe(self, characteristic, callback):
        assert characteristic is self.notifier
        self.notify = callback

    def report_version(self, version):
        assert self.notify is not None
        self.notify(self.notifier, bytearray(_checked(bytes((0x6E, 0x90, 0, version)))))

    async def write(self, _characteristic, packet, *, response):
        assert response
        if packet == _PROBES[0] and self.notify is not None:
            self.notify(self.notifier, bytearray.fromhex("6e09010078"))
        if packet == _PROBES[-1]:
            self.version_requested.set()
            if self.version_gate is not None:
                await self.version_gate.wait()
            if self.version is not None:
                self.report_version(self.version)
        if packet in (_PILLOW, _BACK):
            self.moving.set()

    def movement(self):
        return [packet for packet in self.writes() if packet in (_PILLOW, _PILLOW_DOWN, _BACK, _STOP)]

    def writes(self):
        return [call.args[1] for call in self.client.write_gatt_char.call_args_list]


@pytest.fixture
async def install_receivers(
    hass,
    mock_coordinator_connected,
    mock_establish_connection,
    mock_async_ble_device_from_address,
    enable_custom_integrations,
    monkeypatch,
):
    monkeypatch.setattr(best_mattress, "WRITE_MS", 25)
    entries = []

    async def install(right_version, *, mode=None, with_third=False, products=("VSRM", "VSRM")):
        models = [(_ADDRESSES[0], SIDE_LEFT, 0), (_ADDRESSES[1], SIDE_RIGHT, right_version)]
        if with_third:
            models.append((_THIRD_ADDRESS, SIDE_BOTH, 0))
        receivers = {address: Receiver(version) for address, _, version in models}
        mock_async_ble_device_from_address.side_effect = lambda _hass, address, *_args, **_kwargs: (
            SimpleNamespace(
                address=address,
                name="VSRM",
                details={"source": "local"},
            )
        )

        async def connect(_cls, device, *_args, disconnected_callback, **_kwargs):
            receiver = receivers[device.address]
            receiver.disconnected = disconnected_callback
            receiver.client.is_connected = True
            return receiver.client

        mock_establish_connection.side_effect = connect
        children = [
            {
                "address": address,
                "name": f"Best Mattress {side}",
                "bed_type": BED,
                "protocol_variant": products[index] if index < len(products) else "VSRM",
                "connection_mode": "idle",
                CONF_SIDE: side,
            }
            for index, (address, side, _) in enumerate(models)
        ]
        selected = []
        standalone = children
        if mode is not None:
            selected.append(
                MockConfigEntry(
                    domain=DOMAIN,
                    version=5,
                    minor_version=6,
                    title="Best Mattress pair",
                    data={
                        "name": "Best Mattress pair",
                        "bed_type": BED,
                        CONF_PAIR_ID: _PAIR_ID,
                        CONF_PAIR_MODE: PAIR_MODE_SEPARATE_ADDRESS,
                        CONF_PAIR_CONNECTION_MODE: mode,
                        CONF_PAIR_MEMBER_ADDRESSES: list(_ADDRESSES),
                        CONF_PAIR_CHILDREN: children[:2],
                    },
                )
            )
            standalone = children[2:]
        standalone_entries = [
            MockConfigEntry(domain=DOMAIN, version=5, minor_version=6, data=data, title=data["name"])
            for data in standalone
        ]
        selected.extend(standalone_entries)

        for entry in selected:
            entry.add_to_hass(hass)
            entries.append(entry)
            assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        registry = dr.async_get(hass)
        ids = []
        coordinators = []
        if mode is not None:
            entry = selected[0]
            device = registry.async_get_device_by_identifier((DOMAIN, _PAIR_ID), entry.entry_id)
            assert device is not None
            ids.append(device.id)
            runtime = loaded_runtime(hass, entry.entry_id)
            coordinators.extend(runtime.children[side] for side in (SIDE_LEFT, SIDE_RIGHT))
        for entry in standalone_entries:
            (device,) = dr.async_entries_for_config_entry(registry, entry.entry_id)
            ids.append(device.id)
            coordinators.append(loaded_runtime(hass, entry.entry_id))
        for receiver in receivers.values():
            receiver.client.write_gatt_char.reset_mock()
        return tuple(receivers.values()), coordinators, ids

    yield install
    for entry in reversed(entries):
        await hass.config_entries.async_unload(entry.entry_id)


async def timed_move(hass, devices, **fields):
    await hass.services.async_call(
        DOMAIN,
        "timed_move",
        {"device_id": devices, "motor": "pillow", "direction": "up", "duration_ms": 125, **fields},
        blocking=True,
    )


async def after_sales(hass, device, operation="flat", **fields):
    await hass.services.async_call(DOMAIN, "best_mattress_after_sales", {
        "device_id": device, "operation": operation, "developer_mode": True, "confirmed": True, **fields,
    }, blocking=True)


async def test_mixed_pair_keeps_combined_flat_press(hass, install_receivers):
    (left, right), _, (device,) = await install_receivers(
        0, mode=PAIR_CONNECTION_MODE_CONCURRENT, products=("NYRN", "VSRM"),
    )
    combined = next(
        row.entity_id for row in er.async_entries_for_device(er.async_get(hass), device)
        if row.unique_id.endswith("_preset_flat_both")
    )
    await hass.services.async_call("button", "press", {"entity_id": combined}, blocking=True)
    flat = bytes.fromhex("6e010031a0")
    left_motion = [packet for packet in left.writes() if packet in (flat, _STOP)]
    assert left_motion[:-1] and set(left_motion[:-1]) == {flat}
    assert left_motion[-1] == _STOP
    assert [packet for packet in right.writes() if packet in (flat, _STOP)] == [flat]


@pytest.mark.parametrize("operation", ["head_up", "flat", "control_box_lock"])
async def test_paired_after_sales_preflights_both_receivers(hass, install_receivers, operation):
    receivers, _, (device,) = await install_receivers(None, mode=PAIR_CONNECTION_MODE_CONCURRENT)
    with raises_key("best_mattress_control_unavailable"):
        await after_sales(hass, device, operation)
    forbidden = {_BACK, _STOP, _FLAT, bytes.fromhex("6e010084f3")}
    assert all(forbidden.isdisjoint(receiver.writes()) for receiver in receivers)


async def test_paired_after_sales_refuses_drop_during_other_side_preflight(hass, install_receivers):
    (left, right), (left_coordinator, right_coordinator), (device,) = await install_receivers(
        0, mode=PAIR_CONNECTION_MODE_CONCURRENT,
    )
    assert await left_coordinator.async_ensure_connected()
    await right_coordinator.async_disconnect()
    right.version_requested.clear()
    gate = right.version_gate = asyncio.Event()
    flat = asyncio.create_task(after_sales(hass, device))
    try:
        await asyncio.wait_for(right.version_requested.wait(), 2)
        left.drop()
    finally:
        gate.set()
    with raises_key("bed_changed"):
        await flat
    assert _FLAT not in left.writes() and _FLAT not in right.writes()


async def test_paired_after_sales_rechecks_links_at_the_writer(hass, install_receivers):
    (left, right), coordinators, (device,) = await install_receivers(0, mode=PAIR_CONNECTION_MODE_CONCURRENT)
    for coordinator in coordinators:
        assert await coordinator.async_ensure_connected()
        coordinator.controller._last_write = None
    left_controller, right_controller = (coordinator.controller for coordinator in coordinators)
    with virtual_clock():
        async with left_controller.ble_lock, right_controller.ble_lock:
            flat = asyncio.create_task(after_sales(hass, device))
            await asyncio.sleep(0.05)
            assert not flat.done() and _FLAT not in left.writes() and _FLAT not in right.writes()
            left.drop()
        with pytest.raises(PairedSideError) as raised:
            await flat
    assert raised.value.side_errors[SIDE_RIGHT].translation_key == "bed_changed"
    assert _FLAT not in left.writes() and _FLAT not in right.writes()


async def test_paired_after_sales_replaces_motion_on_ready_links(hass, install_receivers):
    (left, right), coordinators, (device,) = await install_receivers(0, mode=PAIR_CONNECTION_MODE_CONCURRENT)
    for coordinator in coordinators:
        assert await coordinator.async_ensure_connected()
        coordinator.controller._last_write = None
    with virtual_clock() as clock:
        move = asyncio.create_task(timed_move(hass, device, motor="back", duration_ms=900))
        await asyncio.wait_for(asyncio.gather(left.moving.wait(), right.moving.wait()), 1)
        start = clock.now
        await after_sales(hass, device)
        assert clock.now - start < 0.22
        await move
    for receiver in (left, right):
        movement = [frame for frame in receiver.writes() if frame in (_BACK, _STOP, _FLAT)]
        assert movement == [_BACK, _STOP, _FLAT]


async def test_sequential_after_sales_requires_one_side(hass, install_receivers):
    (left, right), _, (device,) = await install_receivers(0, mode=PAIR_CONNECTION_MODE_SEQUENTIAL)
    with raises_key("live_capabilities_sequential"):
        await after_sales(hass, device)
    assert _FLAT not in left.writes() and _FLAT not in right.writes()

    await after_sales(hass, device, side=SIDE_LEFT)
    assert left.writes().count(_FLAT) == 1
    assert _FLAT not in right.writes()


async def test_sequential_after_sales_replaces_motion_on_selected_side(hass, install_receivers):
    (left, right), (coordinator, _), (device,) = await install_receivers(0, mode=PAIR_CONNECTION_MODE_SEQUENTIAL)
    stops = []

    async def write(characteristic, frame, *, response):
        if frame == _STOP:
            stops.append(asyncio.get_running_loop().time())
        await left.write(characteristic, frame, response=response)

    left.client.write_gatt_char.side_effect = write
    with virtual_clock() as clock:
        move = asyncio.create_task(timed_move(hass, device, motor="back", side=SIDE_LEFT, duration_ms=900))
        await asyncio.wait_for(left.moving.wait(), 1)
        start = clock.now
        original_generation = coordinator.connection_generation
        await after_sales(hass, device, side=SIDE_LEFT)
        assert stops and stops[0] - start < 0.1
        assert clock.now - start < 0.6
        assert coordinator.connection_generation != original_generation
        await move
    assert [frame for frame in left.writes() if frame in (_BACK, _STOP, _FLAT)] == [_BACK, _STOP, _FLAT]
    assert not right.movement() and _FLAT not in right.writes()


async def test_sequential_after_sales_validates_replacement_link(hass, install_receivers):
    (left, right), _, (device,) = await install_receivers(0, mode=PAIR_CONNECTION_MODE_SEQUENTIAL)
    with virtual_clock():
        move = asyncio.create_task(timed_move(hass, device, motor="back", side=SIDE_LEFT, duration_ms=900))
        await asyncio.wait_for(left.moving.wait(), 1)
        writer = left.client.services[0].characteristics[0]
        left.client.services = Services([gatt(W1, writer)])
        with raises_key("best_mattress_control_unavailable"):
            await after_sales(hass, device, side=SIDE_LEFT)
        await move
    assert left.movement() == [_BACK, _STOP]
    assert _FLAT not in left.writes() and not right.writes()


async def test_busy_writer_disconnect_does_not_submit_movement(hass, install_receivers, monkeypatch):
    (left, _), (coordinator, _), devices = await install_receivers(0)
    assert await coordinator.async_ensure_connected()
    monkeypatch.setattr(best_mattress, "WRITE_MS", 100)
    controller = coordinator.controller
    controller._last_write = None
    with virtual_clock():
        async with controller.ble_lock:
            move = asyncio.create_task(timed_move(hass, devices[0], motor="back", duration_ms=100))
            await asyncio.sleep(0.28)
            assert not move.done() and left.movement() == []
            left.drop()
        with pytest.raises(HomeAssistantError):
            await move
    assert left.movement() == []


@pytest.mark.parametrize("right_version", [1, None])
async def test_finite_move_checks_all_receivers_before_moving(
    hass, install_receivers, right_version
):
    (left, right), _, devices = await install_receivers(right_version)
    # The selected receiver's version gates the normal-menu pillow key, even
    # when another selected receiver has already passed validation.
    with raises_key("best_mattress_control_unavailable", ServiceValidationError):
        await timed_move(hass, devices)
    assert left.movement() == right.movement() == []

    await timed_move(hass, devices, motor="back")
    for receiver in (left, right):
        assert receiver.movement()[:-1]
        assert set(receiver.movement()[:-1]) == {_BACK}
        assert receiver.movement()[-1] == _STOP


async def test_finite_move_sends_pillow_only_after_both_links_validate(hass, install_receivers):
    (left, right), _, devices = await install_receivers(0)
    await timed_move(hass, devices)
    for receiver in (left, right):
        assert receiver.movement()[:-1]
        assert set(receiver.movement()[:-1]) == {_PILLOW}
        assert receiver.movement()[-1] == _STOP


@pytest.mark.parametrize(
    ("event", "error_key"),
    [("stop", "action_stopped"), ("drop", "bed_changed"), ("reverse", "action_stopped")],
)
async def test_interruption_on_checked_link_during_second_validation_prevents_movement(
    hass,
    install_receivers,
    event,
    error_key,
):
    (left, right), (_, right_coordinator), devices = await install_receivers(0)
    assert await right_coordinator.async_disconnect()
    right.version_requested.clear()
    gate = right.version_gate = asyncio.Event()

    move = asyncio.create_task(timed_move(hass, devices))
    try:
        await asyncio.wait_for(right.version_requested.wait(), 2)
        if event == "stop":
            await hass.services.async_call(
                DOMAIN,
                "stop_all",
                {"device_id": devices[0]},
                blocking=True,
            )
            assert left.movement() == [_STOP]
        elif event == "reverse":
            await timed_move(hass, devices[0], direction="down")
            assert left.movement()[:-1]
            assert set(left.movement()[:-1]) == {_PILLOW_DOWN}
            assert left.movement()[-1] == _STOP
        else:
            left.drop()
        newer_movement = left.movement()
    finally:
        gate.set()
    with raises_key(error_key, ServiceValidationError):
        await move
    assert left.movement() == newer_movement
    assert right.movement() == []


async def test_unrelated_commands_during_validation_do_not_cancel_the_batch(
    hass, install_receivers,
):
    (left, right, third), (_, right_coordinator, _), devices = await install_receivers(
        0, with_third=True,
    )
    assert await right_coordinator.async_disconnect()
    right.version_requested.clear()
    gate = right.version_gate = asyncio.Event()

    move = asyncio.create_task(timed_move(hass, devices[:2]))
    try:
        await asyncio.wait_for(right.version_requested.wait(), 2)
        await hass.services.async_call(DOMAIN, "sync_clock", {"device_id": devices[0]}, blocking=True)
        await timed_move(hass, devices[2], direction="down")
        assert left.movement() == right.movement() == []
        assert third.movement()[:-1]
        assert set(third.movement()[:-1]) == {_PILLOW_DOWN}
        assert third.movement()[-1] == _STOP
    finally:
        gate.set()
    await move
    for receiver in (left, right):
        assert receiver.movement()[:-1]
        assert set(receiver.movement()[:-1]) == {_PILLOW}
        assert receiver.movement()[-1] == _STOP


async def test_changed_version_after_validation_prevents_the_first_write(
    hass,
    install_receivers,
    monkeypatch,
):
    (left, right), (left_coordinator, _), devices = await install_receivers(0)
    original = left_coordinator.controller.prepare_for_movement

    async def change_version():
        await original()
        right.report_version(1)

    monkeypatch.setattr(left_coordinator.controller, "prepare_for_movement", change_version)
    with raises_key("best_mattress_control_unavailable", ServiceValidationError):
        await timed_move(hass, devices)
    assert left.movement() == right.movement() == []


@pytest.mark.parametrize("right_version", [1, None])
async def test_leased_move_checks_the_selected_side_without_moving_the_other(
    hass,
    install_receivers,
    right_version,
):
    (left, right), _, devices = await install_receivers(
        right_version,
        mode=PAIR_CONNECTION_MODE_CONCURRENT,
    )
    with raises_key("best_mattress_control_unavailable", ServiceValidationError):
        await timed_move(hass, devices)
    assert left.movement() == right.movement() == []

    hold = {"hold_owner": "card", "hold_generation": 1}
    with raises_key("best_mattress_control_unavailable", ServiceValidationError):
        await timed_move(hass, devices, side=SIDE_RIGHT, **hold)
    assert left.movement() == right.movement() == []

    hold["hold_generation"] = 2
    command = asyncio.create_task(
        timed_move(hass, devices, side=SIDE_LEFT, duration_ms=500, **hold)
    )
    try:
        await asyncio.wait_for(left.moving.wait(), 2)
    finally:
        await hass.services.async_call(
            DOMAIN,
            "stop_all",
            {"device_id": devices, "side": SIDE_LEFT, **hold},
            blocking=True,
        )
        await command
    assert left.movement()[:-1]
    assert set(left.movement()[:-1]) == {_PILLOW}
    assert left.movement()[-1] == _STOP
    assert right.movement() == []


async def test_leased_move_rechecks_firmware_before_refresh_and_releases(hass, install_receivers):
    (left, right), _, devices = await install_receivers(0)

    async def write(characteristic, packet, *, response):
        await left.write(characteristic, packet, response=response)
        if packet == _PILLOW:
            left.report_version(1)

    left.client.write_gatt_char.side_effect = write
    with raises_key("best_mattress_control_unavailable", ServiceValidationError):
        await timed_move(
            hass,
            devices[0],
            duration_ms=500,
            hold_owner="card",
            hold_generation=1,
        )
    assert left.movement() == [_PILLOW, _STOP]
    assert right.movement() == []


async def test_sequential_pair_allows_independent_motors_and_one_side_pillow(
    hass, install_receivers
):
    (left, right), _, devices = await install_receivers(1, mode=PAIR_CONNECTION_MODE_SEQUENTIAL)
    with raises_key("live_capabilities_sequential", ServiceValidationError):
        await timed_move(hass, devices)
    assert left.movement() == right.movement() == []

    await timed_move(hass, devices, side=SIDE_LEFT)
    assert left.movement()[:-1]
    assert set(left.movement()[:-1]) == {_PILLOW}
    assert left.movement()[-1] == _STOP
    assert right.movement() == []
    left.client.write_gatt_char.reset_mock()

    await timed_move(hass, devices, motor="back")
    for receiver in (left, right):
        assert receiver.movement()[:-1]
        assert set(receiver.movement()[:-1]) == {_BACK}
        assert receiver.movement()[-1] == _STOP


async def test_reversal_interrupts_active_pillow_move(hass, install_receivers, monkeypatch):
    (left, _), _, devices = await install_receivers(0)
    monkeypatch.setattr(best_mattress, "WRITE_MS", 100)
    first = asyncio.create_task(timed_move(hass, devices[0], duration_ms=680))
    try:
        await asyncio.wait_for(left.moving.wait(), 2)
        await timed_move(hass, devices[0], direction="down", duration_ms=160)
    finally:
        await first
    frames = left.movement()
    assert frames[:2] == [_PILLOW, _STOP]
    assert frames[2:-1] and set(frames[2:-1]) == {_PILLOW_DOWN}
    assert frames[-1] == _STOP


@pytest.mark.parametrize("pair_first", [True, False])
async def test_paired_side_reversal_cancels_pending_mixed_batch(hass, install_receivers, pair_first):
    (left, right, standalone), (_, _, receiver), devices = await install_receivers(
        0, mode=PAIR_CONNECTION_MODE_CONCURRENT, with_third=True,
    )
    assert await receiver.async_disconnect()
    standalone.version_requested.clear()
    gate = standalone.version_gate = asyncio.Event()
    batch = asyncio.create_task(timed_move(hass, devices if pair_first else devices[::-1]))
    try:
        await asyncio.wait_for(standalone.version_requested.wait(), 2)
        await timed_move(hass, devices[0], side=SIDE_LEFT, direction="down")
        replacement = left.movement()
        assert replacement[:-1] and set(replacement[:-1]) == {_PILLOW_DOWN}
        assert replacement[-1] == _STOP
    finally:
        gate.set()
    with raises_key("action_stopped", ServiceValidationError):
        await batch
    assert left.movement() == replacement
    assert right.movement() == standalone.movement() == []


_MENU_ACTIONS = (
    ("goto_preset", {"preset": 1}),
    ("save_preset", {"preset": 1, "confirmed": True}),
    ("sync_clock", {}),
    ("set_alarm", {"enabled": False}),
)


@pytest.mark.parametrize(("action", "fields"), _MENU_ACTIONS, ids=[row[0] for row in _MENU_ACTIONS])
async def test_menu_actions_reject_a_version_one_receiver_before_writing(
    hass, install_receivers, action, fields,
):
    (left, right), _, devices = await install_receivers(1)
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(DOMAIN, action, {"device_id": devices, **fields}, blocking=True)
    assert left.writes() == right.writes() == []


@pytest.mark.parametrize(("action", "fields"), _MENU_ACTIONS, ids=[row[0] for row in _MENU_ACTIONS])
async def test_menu_actions_recheck_other_receiver_at_first_write(
    hass, install_receivers, monkeypatch, action, fields,
):
    (left, right), (receiver, _), devices = await install_receivers(0)
    controller = receiver.controller
    assert controller is not None
    ready = asyncio.Event()
    original = controller._write_gatt_with_retry

    async def queued_write(*args, **kwargs):
        ready.set()
        await original(*args, **kwargs)

    monkeypatch.setattr(controller, "_write_gatt_with_retry", queued_write)
    async with controller._ble_lock:
        command = asyncio.create_task(hass.services.async_call(
            DOMAIN, action, {"device_id": devices, **fields}, blocking=True,
        ))
        await asyncio.wait_for(ready.wait(), 2)
        right.report_version(1)
    with pytest.raises(ServiceValidationError):
        await command
    assert left.writes() == right.writes() == []


@pytest.mark.parametrize("loses_capability", [False, True])
async def test_stop_during_alarm_cancel_finishes_or_reports_failure(hass, install_receivers, loses_capability):
    (left, _), (receiver, _), devices = await install_receivers(0)
    alarm_submitted = asyncio.Event()
    finish_write = asyncio.Event()

    async def write(characteristic, packet, *, response):
        await left.write(characteristic, packet, response=response)
        if packet == _CANCEL_ALARM_FIRST:
            alarm_submitted.set()
            await finish_write.wait()

    left.client.write_gatt_char.side_effect = write
    alarm = asyncio.create_task(hass.services.async_call(
        DOMAIN, "set_alarm", {"device_id": devices[0], "enabled": False}, blocking=True,
    ))
    try:
        await asyncio.wait_for(alarm_submitted.wait(), 2)
        epoch = receiver.stop_epoch
        stop = asyncio.create_task(hass.services.async_call(
            DOMAIN, "stop_all", {"device_id": devices[0]}, blocking=True,
        ))
        async with asyncio.timeout(2):
            while receiver.stop_epoch == epoch:
                await asyncio.sleep(0)
        if loses_capability:
            left.report_version(1)
    finally:
        finish_write.set()
    if loses_capability:
        with raises_key("best_mattress_control_unavailable", ServiceValidationError):
            await alarm
        assert left.writes()[:1] == [_CANCEL_ALARM_FIRST]
    else:
        await alarm
    await stop
    alarm_frames = [_CANCEL_ALARM_FIRST] if loses_capability else [_CANCEL_ALARM_FIRST, _CANCEL_ALARM_SECOND]
    assert left.writes() == [*alarm_frames, _STOP]
