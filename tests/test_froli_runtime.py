"""Froli admission uses live-route native evidence and owns failed setup links."""

import asyncio
import gc
import logging
from contextlib import ExitStack, nullcontext
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from bleak.backends.device import BLEDevice
from bleak.exc import BleakError
from homeassistant.helpers.issue_registry import async_get as async_get_issue_registry
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.adapter import AdapterSelectionResult
from custom_components.adjustable_bed.address_lock import async_get_connect_lock
from custom_components.adjustable_bed.beds.vibradorm.app import (
    MASSAGE_SPEED,
    MASSAGE_ZONES,
)
from custom_components.adjustable_bed.bluetooth_bond import (
    BluezReadStatus,
    LocalBondInventory,
    LocalBondRecord,
)
from custom_components.adjustable_bed.bluetooth_transport import (
    ConnectionPath,
    PathPrediction,
    TransportClass,
)
from custom_components.adjustable_bed.bond_verification import (
    BondEvidence,
    BondEvidenceKind,
    BondOwner,
    BondVerificationStatus,
    build_bond_context,
)
from custom_components.adjustable_bed.button import ControllerActionButton
from custom_components.adjustable_bed.config_flow import (
    AdjustableBedConfigFlow,
    _vibradorm_app_data,
)
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.repairs import PairingRequiredRepairFlow
from custom_components.adjustable_bed.unsupported import create_pairing_required_issue
from tests.test_froli import make_froli
from tests.test_vibradorm_vmat import frames as all_frames

ADDRESS = "11:22:33:44:55:66"
LOCAL = ConnectionPath("AA:BB:CC:DD:EE:FF", transport=TransportClass.LOCAL, adapter="hci0")
OTHER = ConnectionPath("BB:CC:DD:EE:FF:00", transport=TransportClass.LOCAL, adapter="hci1")
PROXY = ConnectionPath("proxy-source", transport=TransportClass.PROXY)
PREFIX = "custom_components.adjustable_bed.coordinator_connection."
ISSUE_ID = "pairing_required_11_22_33_44_55_66"


def frames(controller):
    """Control writes, excluding the independently verified setup transaction."""
    setup = {"01b34c01", "01b3f401", "01a0c8", "01a0c9", "01a0ca00", "01a0ca", "01a0cc", "01a7"}
    return [frame for frame in all_frames(controller) if frame not in setup]

pytestmark = pytest.mark.usefixtures("instant_vmat_settle")


def data():
    return _vibradorm_app_data({
        "address": ADDRESS, const.CONF_BED_TYPE: const.BED_TYPE_VIBRADORM_APP,
        const.CONF_VIBRADORM_APP_PROFILE: "froli",
    }, {const.CONF_VIBRADORM_VMAT_REMOTE: "03"})


def native(path=LOCAL):
    return BondEvidence(
        BondVerificationStatus.NATIVE_OS_STATE, BondOwner.from_path(path), "native", "now",
        kind=BondEvidenceKind.NATIVE_OS_STATE,
    )


async def test_queued_cleanup_cannot_disconnect_a_successor_setup_client(hass):
    lock = async_get_connect_lock(hass, ADDRESS)
    original, successor = make_froli().client, make_froli().client
    original.disconnect = AsyncMock()
    successor.disconnect = AsyncMock()
    await lock.acquire()
    lock.retain_setup_client(original)
    cleanup = asyncio.create_task(lock.async_release_setup_client(expected_client=original))
    await asyncio.sleep(0)
    assert not cleanup.done()
    original.is_connected = False
    lock.retain_setup_client(successor)
    lock.release()
    await cleanup
    original.disconnect.assert_not_awaited()
    successor.disconnect.assert_not_awaited()
    assert lock.retained_setup_client is successor
    successor.is_connected = False


@pytest.mark.parametrize("control_path", [LOCAL, OTHER, PROXY], ids=["same_host", "different_host", "proxy"])
async def test_first_bond_setup_closes_before_separately_proven_public_control(hass, control_path):
    entry = MockConfigEntry(domain=const.DOMAIN, data=data())
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    coordinator._max_retries = 1
    setup, control = make_froli(), make_froli()
    bonded = False

    async def pair():
        nonlocal bonded
        bonded = True

    async def disconnect():
        setup.client.is_connected = False

    setup.client.pair = AsyncMock(side_effect=pair)
    setup.client.disconnect = AsyncMock(side_effect=disconnect)
    control.client.disconnect = AsyncMock(side_effect=lambda: setattr(control.client, "is_connected", False))

    async def inventory(_address):
        return LocalBondInventory(BluezReadStatus.OK, (LocalBondRecord(
            ADDRESS, "/org/bluez/hci0/dev_11_22_33_44_55_66", "/org/bluez/hci0", LOCAL.source, bonded=bonded,
        ),))

    def source(client):
        return LOCAL.source if client is setup.client else control_path.source

    device = BLEDevice(ADDRESS, "Bed", {"source": LOCAL.source})
    try:
        with (
            patch(PREFIX + "select_adapter", return_value=AdapterSelectionResult(device, LOCAL.source, -50, True, [LOCAL.source])),
            patch(PREFIX + "async_connection_paths", return_value=()),
            patch(PREFIX + "establish_connection", new=AsyncMock(side_effect=[setup.client, control.client])) as establish,
            patch(PREFIX + "client_source", side_effect=source),
            patch(PREFIX + "async_path_for_source", side_effect=lambda _hass, s, **_kwargs: LOCAL if s == LOCAL.source else control_path),
            patch(PREFIX + "close_stale_connections_by_address", new=AsyncMock()),
            patch(PREFIX + "connection_reachability", return_value=None),
            patch("custom_components.adjustable_bed.bond_verification.async_read_local_bonds", new=AsyncMock(side_effect=inventory)),
            patch.object(coordinator, "_async_raise_pairing_issue", new=AsyncMock()),
        ):
            assert await coordinator.async_connect() is (control_path == LOCAL)
            setup.client.pair.assert_awaited_once()
            assert not setup.client.is_connected
            assert all_frames(setup) == ["01b34c01", "01b3f401", "01a0c8", "01a0c9", "01a0ca00", "01a0ca", "01a0cc", "01a7"]
            assert establish.await_count == 2
            assert all_frames(control) == []
            if control_path == LOCAL:
                async def rgb(controller):
                    await controller.set_mood_color((18, 52, 86))
                await coordinator.async_execute_controller_command(rgb, skip_disconnect=True, read_positions_after_operation=False)
                assert all_frames(control) == ["10770100123456"]
            else:
                assert not coordinator._link_ready and coordinator.controller is None
    finally:
        setup.client.is_connected = control.client.is_connected = False
        await coordinator.async_shutdown()


@pytest.mark.parametrize("outcome", ["success", "proof_failure", "failure_live", "cancel"])
async def test_public_live_repair_drains_rgb_and_owns_address_through_settled_teardown(hass, outcome):
    entry = MockConfigEntry(domain=const.DOMAIN, data=data())
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    coordinator._max_retries = 1
    hass.data.setdefault(const.DOMAIN, {})[entry.entry_id] = coordinator
    c = make_froli()
    lock = async_get_connect_lock(hass, ADDRESS)
    rgb_started, rgb_finish = asyncio.Event(), asyncio.Event()
    repair_requested, setup_started, setup_finish = (asyncio.Event() for _ in range(3))
    address_waiting, address_entered, address_refused = (asyncio.Event() for _ in range(3))
    bonded = True
    order = []

    async def inventory(_address):
        assert lock.locked()
        return LocalBondInventory(BluezReadStatus.OK, (LocalBondRecord(
            ADDRESS, "/org/bluez/hci0/dev_11_22_33_44_55_66", "/org/bluez/hci0", LOCAL.source, bonded=bonded,
        ),))

    async def pair():
        nonlocal bonded
        bonded = outcome == "success"

    async def disconnect():
        order.append("disconnect")
        if outcome == "failure_live":
            raise BleakError("native link survived")
        c.client.is_connected = False

    async def write(_char, packet, **_kwargs):
        if packet.hex() == "10770100123456":
            order.append("rgb_start")
            rgb_started.set()
            await rgb_finish.wait()
            order.append("rgb_done")
        else:
            assert lock.locked()
            assert "rgb_done" in order
            if packet.hex() == "01b34c01":
                order.append("setup_start")
                setup_started.set()
                await setup_finish.wait()
                order.append("setup_done")
            elif packet.hex() == "01a7":
                order.append("close")

    async def competing_setup():
        address_waiting.set()
        try:
            async with lock:
                assert not c.client.is_connected
                address_entered.set()
        except ConnectionError:
            address_refused.set()

    c.client.pair = AsyncMock(side_effect=pair)
    c.client.disconnect = AsyncMock(side_effect=disconnect)
    c.client.write_gatt_char.side_effect = write
    device = BLEDevice(ADDRESS, "Bed", {"source": LOCAL.source})
    tasks = []
    request_stop = coordinator.command_scheduler.request_stop

    def observe_stop(resources):
        epoch = request_stop(resources)
        repair_requested.set()
        return epoch

    try:
        with (
            patch(PREFIX + "select_adapter", return_value=AdapterSelectionResult(device, LOCAL.source, -50, True, [LOCAL.source])),
            patch(PREFIX + "async_connection_paths", return_value=()),
            patch(PREFIX + "establish_connection", new=AsyncMock(return_value=c.client)),
            patch(PREFIX + "client_source", return_value=LOCAL.source),
            patch(PREFIX + "async_path_for_source", return_value=LOCAL),
            patch(PREFIX + "close_stale_connections_by_address", new=AsyncMock()),
            patch(PREFIX + "connection_reachability", return_value=None),
            patch("custom_components.adjustable_bed.bond_verification.async_read_local_bonds", new=AsyncMock(side_effect=inventory)) as read,
            patch.object(coordinator, "_async_raise_pairing_issue", new=AsyncMock()),
            patch.object(coordinator.command_scheduler, "request_stop", side_effect=observe_stop),
        ):
            assert await coordinator.async_connect()

            async def rgb(controller):
                await controller.set_mood_color((18, 52, 86))

            running = asyncio.create_task(coordinator.async_execute_controller_command(
                rgb, skip_disconnect=True, read_positions_after_operation=False,
            ))
            tasks.append(running)
            await asyncio.wait_for(rgb_started.wait(), 1)
            bonded = False
            await create_pairing_required_issue(hass, ADDRESS, "Bed", entry.entry_id)
            flow = PairingRequiredRepairFlow(ADDRESS, "Bed", entry.entry_id)
            flow.hass = hass
            repairing = asyncio.create_task(flow.async_step_confirm({}))
            tasks.append(repairing)
            await asyncio.wait_for(repair_requested.wait(), 1)
            assert not setup_started.is_set()
            assert read.await_count == 1  # No proof, reads or setup overlap RGB.
            c.client.disconnect.assert_not_awaited()
            queued_command = AsyncMock()
            queued = asyncio.create_task(coordinator.async_execute_controller_command(queued_command))
            tasks.append(queued)
            rgb_finish.set()
            await asyncio.wait_for(setup_started.wait(), 1)
            assert order[:3] == ["rgb_start", "rgb_done", "setup_start"]
            assert c.client.stop_notify.await_count == 1  # Ordinary callback retired before ReadDIS.
            competitor = asyncio.create_task(competing_setup())
            tasks.append(competitor)
            await address_waiting.wait()
            assert not address_entered.is_set()
            queued_command.assert_not_awaited()
            if outcome == "cancel":
                repairing.cancel()
                await asyncio.sleep(0)
                assert not repairing.done()
                c.client.disconnect.assert_not_awaited()
                assert "close" not in order
            setup_finish.set()
            if outcome == "cancel":
                with pytest.raises(asyncio.CancelledError):
                    await repairing
            else:
                result = await repairing
                assert result["type"] == ("create_entry" if outcome == "success" else "abort")
            await running
            await queued
            await competitor
            queued_command.assert_not_awaited()
            assert order.index("setup_done") < order.index("close") < order.index("disconnect")
            assert bool(async_get_issue_registry(hass).async_get_issue(const.DOMAIN, ISSUE_ID)) is (outcome != "success")
            assert not coordinator._link_ready
            if outcome == "failure_live":
                assert address_refused.is_set() and not address_entered.is_set()
                assert lock.retained_setup_client is c.client
                command = AsyncMock()
                with pytest.raises(ConnectionError):
                    await coordinator.async_execute_controller_command(command)
                command.assert_not_awaited()
            else:
                assert address_entered.is_set()
    finally:
        rgb_finish.set()
        setup_finish.set()
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        c.client.is_connected = False
        await coordinator.async_shutdown()


@pytest.mark.parametrize("member,cancel_owner,rpc_error,stall_cleanup,cancel_at_completion,scenario", [
    (member, cancel_owner, rpc_error, False, False, "normal")
    for member in ("StopNotify", "Pair", "Disconnect")
    for cancel_owner in (False, True)
    for rpc_error in (False, True)
] + [("Pair", False, False, True, False, "normal"),
     ("Disconnect", False, False, False, True, "normal"),
     ("Disconnect", False, True, False, True, "normal"),
     ("Pair", False, False, False, False, "profile_change"),
     ("Pair", True, False, False, False, "bed_type_change"),
     ("Disconnect", True, False, False, False, "setup_failure"),
     ("Disconnect", False, True, False, True, "setup_failure")])
async def test_public_repair_owns_actual_bluez_rpc_beyond_bounded_wait(hass, caplog, member, cancel_owner, rpc_error, stall_cleanup, cancel_at_completion, scenario):
    from bleak.backends.bluezdbus.client import BleakClientBlueZDBus
    from dbus_fast.constants import MessageType
    from dbus_fast.message import Message

    entry = MockConfigEntry(domain=const.DOMAIN, data=data())
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    hass.data.setdefault(const.DOMAIN, {})[entry.entry_id] = coordinator
    c = make_froli()
    lock = async_get_connect_lock(hass, ADDRESS)
    backend = BleakClientBlueZDBus(ADDRESS, bluez={}, timeout=10)
    backend._device_path = "/org/bluez/hci0/dev_11_22_33_44_55_66"
    backend._is_connected = True
    backend.services = c.client.services
    for service in c.client.services:
        for char in service.characteristics:
            char.obj = (backend._device_path + "/char" + str(char.handle), {})
    native_reply = asyncio.get_running_loop().create_future()
    cleanup_reply = asyncio.get_running_loop().create_future() if stall_cleanup else None
    issued = asyncio.Event()
    cleanup_issued = asyncio.Event()
    bonded = True
    order = []
    repairing = None
    queued_setup = None
    owner = None
    delayed = False
    loop = asyncio.get_running_loop()
    prior_exception_handler = loop.get_exception_handler()
    unobserved = []
    caplog.set_level(logging.DEBUG, logger="custom_components.adjustable_bed.coordinator")

    def loop_exception(_loop, context):
        unobserved.append(context)
        if prior_exception_handler is not None:
            prior_exception_handler(_loop, context)
        else:
            _loop.default_exception_handler(context)

    loop.set_exception_handler(loop_exception)

    def rpc_reply():
        return Message(
            message_type=MessageType.ERROR if rpc_error else MessageType.METHOD_RETURN,
            error_name="org.bluez.Error.Failed" if rpc_error else None, reply_serial=1,
            signature="s" if rpc_error else "", body=["native operation failed"] if rpc_error else [],
        )

    async def inventory(_address):
        return LocalBondInventory(BluezReadStatus.OK, (LocalBondRecord(
            ADDRESS, backend._device_path, "/org/bluez/hci0", LOCAL.source, bonded=bonded,
        ),))

    def disconnected():
        backend._is_connected = c.client.is_connected = False
        backend.services = None
        if backend._disconnecting_event is not None:
            backend._disconnecting_event.set()

    async def call(message):
        nonlocal delayed, bonded
        order.append(message.member + "_issued")
        if message.member == member and not delayed:
            delayed = True
            issued.set()
            if cancel_at_completion:
                native_task, flow_task = asyncio.current_task(), repairing
                assert native_task is not None and flow_task is not None
                native_task.add_done_callback(lambda _task: flow_task.cancel())
            # The installed backend awaits this D-Bus reply. Its native lifetime
            # is independent of cancelling a Python waiter or a Repair deadline.
            reply = await asyncio.shield(native_reply)
            order.append(message.member + "_replied")
            if reply.message_type == MessageType.ERROR:
                return reply
        elif message.member == "Disconnect" and cleanup_reply is not None:
            cleanup_issued.set()
            reply = await asyncio.shield(cleanup_reply)
            order.append("Disconnect_replied")
        else:
            reply = Message(message_type=MessageType.METHOD_RETURN, reply_serial=1)
        if message.member == "Pair":
            bonded = True
        elif message.member == "Disconnect":
            disconnected()
        return reply

    async def setup_already_waiting_for_address():
        with pytest.raises(ConnectionError):
            async with lock:
                pytest.fail("A queued caller must recheck the transferred native owner")

    bus = MagicMock()
    bus.call = AsyncMock(side_effect=call)
    bus.disconnect.side_effect = disconnected
    bus.wait_for_disconnect = AsyncMock()
    backend._bus = bus
    manager = MagicMock()
    manager.is_paired.side_effect = lambda _path: bonded
    manager.get_device_address.return_value = ADDRESS
    # These are the INSTALLED backend implementations, not replacement bodies.
    c.client.stop_notify = AsyncMock(wraps=backend.stop_notify)
    c.client.pair = AsyncMock(wraps=backend.pair)
    c.client.disconnect = AsyncMock(wraps=backend.disconnect)
    c.client.write_gatt_char.side_effect = lambda _char, packet, **_kw: order.append(
        "close" if packet.hex() == "01a7" else "query"
    )
    device = BLEDevice(ADDRESS, "Bed", {"source": LOCAL.source})
    try:
        with (
            patch(PREFIX + "select_adapter", return_value=AdapterSelectionResult(device, LOCAL.source, -50, True, [LOCAL.source])),
            patch(PREFIX + "async_connection_paths", return_value=()),
            patch(PREFIX + "establish_connection", new=AsyncMock(return_value=c.client)),
            patch(PREFIX + "client_source", return_value=LOCAL.source),
            patch(PREFIX + "async_path_for_source", return_value=LOCAL),
            patch(PREFIX + "close_stale_connections_by_address", new=AsyncMock()),
            patch(PREFIX + "connection_reachability", return_value=None),
            patch("custom_components.adjustable_bed.bond_verification.async_read_local_bonds", new=AsyncMock(side_effect=inventory)),
            patch("bleak.backends.bluezdbus.client.get_global_bluez_manager", new=AsyncMock(return_value=manager)),
            patch("bleak.backends.bluezdbus.client.async_timeout", wraps=asyncio.timeout) as native_timeout,
            patch("custom_components.adjustable_bed.coordinator_bonds.VIBRADORM_VMAT_ONBOARDING_TIMEOUT_SECONDS", 0.15),
            patch("custom_components.adjustable_bed.coordinator_bonds._FROLI_TEARDOWN_WAIT_SECONDS", 0.05),
        ):
            assert await coordinator.async_connect()
            bonded = False
            if scenario == "setup_failure":
                c.client.read_gatt_char.side_effect = RuntimeError("setup failed before teardown")
            await create_pairing_required_issue(hass, ADDRESS, "Bed", entry.entry_id)
            flow = PairingRequiredRepairFlow(ADDRESS, "Bed", entry.entry_id)
            flow.hass = hass
            repairing = asyncio.create_task(flow.async_step_confirm({}))
            await asyncio.wait_for(issued.wait(), 1)
            if scenario in ("profile_change", "bed_type_change"):
                changed = dict(entry.data)
                changed[const.CONF_VIBRADORM_APP_PROFILE] = "vmat"
                if scenario == "bed_type_change":
                    changed[const.CONF_BED_TYPE] = const.BED_TYPE_OKIN_CST
                    coordinator._bed_type = const.BED_TYPE_OKIN_CST
                hass.config_entries.async_update_entry(entry, data=changed)
            if cancel_at_completion:
                native_reply.set_result(rpc_reply())
                with pytest.raises(asyncio.CancelledError):
                    await asyncio.wait_for(repairing, 0.5)
                assert lock.retained_setup_operation is None
                if rpc_error:
                    assert c.client.is_connected and lock.retained_setup_client is c.client
                    assert any(
                        record.getMessage() == "Froli teardown operation failed"
                        and record.exc_info and isinstance(record.exc_info[1], BleakError)
                        for record in caplog.records
                    )
                    await coordinator.async_disconnect()
                assert coordinator.client is None
                assert not c.client.is_connected and not lock.locked()
                assert async_get_issue_registry(hass).async_get_issue(const.DOMAIN, ISSUE_ID)
                gc.collect()
                await asyncio.sleep(0)
                assert not unobserved
                return
            queued_setup = asyncio.create_task(setup_already_waiting_for_address())
            await asyncio.sleep(0)  # Already queued on the physical lock BEFORE ownership transfer.
            assert not queued_setup.done()
            if cancel_owner:
                repairing.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await asyncio.wait_for(repairing, 0.5)
            else:
                result = await asyncio.wait_for(repairing, 0.5)
                assert result["type"] == "abort" and result["reason"] == "pairing_failed"
            await asyncio.wait_for(queued_setup, 0.2)
            assert not native_reply.done()  # Deadline/cancellation did NOT cancel the D-Bus reply.
            assert not coordinator._command_lock.locked() and not coordinator._lock.locked()
            assert not lock.locked()
            owner = lock.retained_setup_operation
            assert owner is not None and not owner.done()
            assert lock.retained_setup_client is c.client
            assert not coordinator._link_ready
            assert async_get_issue_registry(hass).async_get_issue(const.DOMAIN, ISSUE_ID)
            assert order.count("Disconnect_issued") == int(member == "Disconnect")
            # The installed backend's ten-second wait has NOT begun while the
            # Device1.Disconnect reply is pending, even after Repair times out.
            native_timeout.assert_not_called()
            if member == "Disconnect" and not rpc_error:
                disconnected()  # PropertiesChanged may precede the RPC reply.
                assert lock.retained_setup_client is c.client  # Still fenced despite native link-down.
            if member != "Disconnect":
                assert "close" not in order
            # Public retries are bounded, and no second native RPC is issued.
            assert not await asyncio.wait_for(coordinator.async_disconnect(), 0.2)
            with pytest.raises(ConnectionError):
                async with lock:
                    pytest.fail("A native RPC still owns the address")
            assert not await asyncio.wait_for(coordinator.async_pair_now(), 0.2)
            command = AsyncMock()
            with pytest.raises(ConnectionError):
                await asyncio.wait_for(coordinator.async_execute_controller_command(command), 0.2)
            command.assert_not_awaited()
            assert order.count("Disconnect_issued") == int(member == "Disconnect")
            native_reply.set_result(rpc_reply())
            if cleanup_reply is not None:
                await asyncio.wait_for(cleanup_issued.wait(), 1)
                assert lock.locked() and not owner.done()
                assert not coordinator._lock.locked() and not coordinator._command_lock.locked()
                assert not await asyncio.wait_for(coordinator.async_disconnect(), 0.2)
                assert not await asyncio.wait_for(coordinator.async_pair_now(), 0.2)
                with pytest.raises(ConnectionError):
                    async with lock:
                        pytest.fail("Deferred teardown still owns this address")
                assert order.count("Disconnect_issued") == 1
                cleanup_reply.set_result(Message(message_type=MessageType.METHOD_RETURN, reply_serial=1))
            await asyncio.wait_for(asyncio.shield(owner), 1)
            await asyncio.sleep(0)  # The owner observes its terminal task result.
            assert lock.retained_setup_operation is None
            if member == "Disconnect" and rpc_error:
                assert lock.retained_setup_client is c.client and c.client.is_connected
                with pytest.raises(ConnectionError):
                    async with lock:
                        pytest.fail("A failed disconnect still owns the live link")
                await coordinator.async_disconnect()  # A settled failed RPC may now be retried.
                assert order.count("Disconnect_issued") == 2
            else:
                assert not c.client.is_connected and lock.retained_setup_client is None
                assert order.count("Disconnect_issued") == 1
            if member == "StopNotify":
                assert "query" not in order and "close" not in order and "Pair_issued" not in order
            elif member == "Pair":
                assert order.index("Pair_replied") < order.index("close") < order.index("Disconnect_issued")
            assert native_reply.done() and repairing.done() and owner.done()
            async with lock:
                pass  # Handoff becomes possible only after the native RPC and cleanup settled.
            assert not unobserved
    finally:
        if not native_reply.done():
            native_reply.set_result(Message(message_type=MessageType.METHOD_RETURN, reply_serial=1))
        if cleanup_reply is not None and not cleanup_reply.done():
            cleanup_reply.set_result(Message(message_type=MessageType.METHOD_RETURN, reply_serial=1))
        if repairing is not None:
            await asyncio.gather(repairing, return_exceptions=True)
        if queued_setup is not None:
            await asyncio.gather(queued_setup, return_exceptions=True)
        owned = lock.retained_setup_operation or owner
        if owned is not None:
            await asyncio.gather(owned, return_exceptions=True)
        c.client.is_connected = backend._is_connected = False
        try:
            await coordinator.async_shutdown()
        finally:
            loop.set_exception_handler(prior_exception_handler)


@pytest.mark.parametrize("route,member,outcome", [
    (route, member, outcome)
    for route in ("initial", "repair")
    for member in ("Pair", "SetupStopNotify", "SetupStartNotify", "DISRead1", "DISRead2", "DISRead3")
    for outcome in ("deadline", "cancel", "before_deadline", "dbus_error")
] + [("initial", "Pair", "remove"), ("initial", "SetupStopNotify", "remove"),
     ("repair", "SetupStopNotify", "cancel_after_failure"),
     ("initial", "Pair", "noop_disconnect"),
     ("initial", "Pair", "retry_disconnect_stall"),
     ("initial", "Pair", "retry_vmat_disconnect_cancel"),
     ("initial", "Pair", "retry_vmat_disconnect_deadline")]
  + [(route, member, outcome)
     for route in ("initial", "repair")
     for member in ("SetupStartNotify", "DISRead3")
     for outcome in ("link_drop_cancel", "link_drop_deadline")])
async def test_public_froli_setup_and_repair_retain_pair_and_temporary_stop_notify(hass, route, member, outcome):
    from bleak.backends.bluezdbus.client import BleakClientBlueZDBus
    from dbus_fast.constants import MessageType
    from dbus_fast.message import Message

    from custom_components.adjustable_bed.bluetooth_freshness import (
        AdvertisementEvidence,
        FreshnessStatus,
    )
    from custom_components.adjustable_bed.profiles.vibradorm import FROLI_QUERY_STAGES

    entry = MockConfigEntry(domain=const.DOMAIN, data=data())
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    hass.data.setdefault(const.DOMAIN, {})[entry.entry_id] = coordinator
    c = make_froli()
    lock = async_get_connect_lock(hass, ADDRESS)
    backend = BleakClientBlueZDBus(ADDRESS, bluez={}, timeout=10)
    backend._device_path = "/org/bluez/hci0/dev_11_22_33_44_55_66"
    backend._is_connected = True
    backend.services = c.client.services
    for service in c.client.services:
        for char in service.characteristics:
            char.obj = (backend._device_path + "/char" + str(char.handle), {})
    reply = asyncio.get_running_loop().create_future()
    changed_profile = outcome.startswith("retry_vmat_")
    retry_reply = asyncio.get_running_loop().create_future() if outcome == "retry_disconnect_stall" or changed_profile else None
    retry_issued = asyncio.Event()
    disconnect_count = 0
    issued = asyncio.Event()
    bonded = route == "repair"
    order = []
    stop_count = start_count = read_count = 0
    pending_member = "ReadValue" if member.startswith("DISRead") else (
        "StartNotify" if member == "SetupStartNotify" else "Pair" if member == "Pair" else "StopNotify"
    )
    queued_caller = None
    loop_errors = []
    loop = asyncio.get_running_loop()
    prior_exception_handler = loop.get_exception_handler()
    loop.set_exception_handler(lambda _loop, context: loop_errors.append(context))

    def response(*, error=False):
        return Message(
            message_type=MessageType.ERROR if error else MessageType.METHOD_RETURN,
            error_name="org.bluez.Error.Failed" if error else None,
            reply_serial=1,
            signature="s" if error else "ay" if pending_member == "ReadValue" else "",
            body=["late native failure"] if error else [b"model"] if pending_member == "ReadValue" else [],
        )
    caller, owner = None, None
    flows = []

    async def inventory(_address):
        return LocalBondInventory(BluezReadStatus.OK, (LocalBondRecord(
            ADDRESS, backend._device_path, "/org/bluez/hci0", LOCAL.source, bonded=bonded,
        ),))

    def disconnected():
        backend._is_connected = c.client.is_connected = False
        backend.services = None
        if backend._disconnecting_event is not None:
            backend._disconnecting_event.set()

    async def call(message):
        nonlocal bonded, stop_count, disconnect_count, start_count, read_count
        order.append(message.member + "_issued")
        if message.member == "Disconnect" and retry_reply is not None:
            disconnect_count += 1
            if disconnect_count == 1:
                return Message(message_type=MessageType.ERROR, error_name="org.bluez.Error.Failed",
                               reply_serial=1, signature="s", body=["native disconnect failed"])
            retry_issued.set()
            result = await asyncio.shield(retry_reply)
            disconnected()
            return result
        if message.member == "StopNotify":
            stop_count += 1
        if message.member == "StartNotify":
            start_count += 1
        if message.member == "ReadValue" and not bonded:
            read_count += 1
        if member.startswith("DISRead"):
            target = message.member == "ReadValue" and not bonded and read_count == int(member[-1])
        elif member == "SetupStartNotify":
            target = message.member == "StartNotify" and start_count == (1 if route == "initial" else 2)
        else:
            target = message.member == "Pair" if member == "Pair" else (
                message.member == "StopNotify" and stop_count == (1 if route == "initial" else 2)
            )
        if target:
            issued.set()
            result = await asyncio.shield(reply)  # Independent native D-Bus lifetime.
            order.append(message.member + "_replied")
            if result.message_type == MessageType.ERROR:
                return result
        else:
            result = Message(message_type=MessageType.METHOD_RETURN, reply_serial=1,
                             signature="ay" if message.member == "ReadValue" else "",
                             body=[b"model"] if message.member == "ReadValue" else [])
        if message.member == "Pair":
            bonded = True
        elif message.member == "Disconnect":
            disconnected()
        return result

    bus = MagicMock()
    bus.call = AsyncMock(side_effect=call)
    bus.disconnect.side_effect = disconnected
    bus.wait_for_disconnect = AsyncMock()
    backend._bus = bus
    manager = MagicMock()
    manager.is_paired.side_effect = lambda _path: bonded
    manager.get_device_address.return_value = ADDRESS
    c.client.pair = AsyncMock(wraps=backend.pair)
    c.client.stop_notify = AsyncMock(wraps=backend.stop_notify)
    if member == "SetupStartNotify" or member.startswith("DISRead"):
        async def start_notify(char, callback):
            await backend.start_notify(char, callback, bluez={})
        c.client.start_notify = AsyncMock(side_effect=start_notify)
    if member.startswith("DISRead"):
        c.client.read_gatt_char = AsyncMock(wraps=backend.read_gatt_char)
    c.client.disconnect = AsyncMock(wraps=backend.disconnect)
    async def write(_char, packet, **_kwargs):
        order.append("close" if packet.hex() == "01a7" else "query")
        if packet in {stage[1] for stage in FROLI_QUERY_STAGES}:
            # Native ownership is driven by replies, not racing millisecond timers.
            char, callback = c.client.start_notify.call_args.args
            callback(char, bytearray(b"\x00"))
        if packet.hex() == "01a7" and outcome == "noop_disconnect":
            backend._bus = None  # Installed no-op return; captured client still reports live.

    c.client.write_gatt_char.side_effect = write
    device = BLEDevice(ADDRESS, "Bed", {"source": LOCAL.source})
    prediction = PathPrediction(LOCAL, (LOCAL,))
    prefix = "custom_components.adjustable_bed.config_flow."

    def new_flow():
        flow = AdjustableBedConfigFlow()
        flow.hass, flow.context, flow._manual_data = hass, {}, data()
        flows.append(flow)
        return flow

    try:
        with ExitStack() as stack:
            setup_connect = stack.enter_context(patch("bleak_retry_connector.establish_connection", new=AsyncMock(return_value=c.client)))
            native_read = stack.enter_context(patch("custom_components.adjustable_bed.bond_verification.async_read_local_bonds", new=AsyncMock(side_effect=inventory)))
            for patcher in (
                patch(PREFIX + "select_adapter", return_value=AdapterSelectionResult(device, LOCAL.source, -50, True, [LOCAL.source])),
                patch(PREFIX + "async_connection_paths", return_value=()),
                patch(PREFIX + "establish_connection", new=AsyncMock(return_value=c.client)),
                patch(PREFIX + "client_source", return_value=LOCAL.source),
                patch(PREFIX + "async_path_for_source", return_value=LOCAL),
                patch(PREFIX + "close_stale_connections_by_address", new=AsyncMock()),
                patch(PREFIX + "connection_reachability", return_value=None),
                patch(prefix + "async_predict_path", return_value=prediction),
                patch(prefix + "async_wait_for_advertisement", new=AsyncMock(return_value=(AdvertisementEvidence(FreshnessStatus.FRESH, source=LOCAL.source), device))),
                patch(prefix + "client_source", return_value=LOCAL.source),
                patch(prefix + "async_path_for_source", return_value=LOCAL),
                patch(prefix + "async_read_local_bonds", new=AsyncMock(side_effect=inventory)),
                patch("bleak.backends.bluezdbus.client.get_global_bluez_manager", new=AsyncMock(return_value=manager)),
                patch(prefix + "VIBRADORM_VMAT_ONBOARDING_TIMEOUT_SECONDS", 0.15),
                patch("custom_components.adjustable_bed.coordinator_bonds.VIBRADORM_VMAT_ONBOARDING_TIMEOUT_SECONDS", 0.15),
                patch("custom_components.adjustable_bed.beds.vibradorm.froli_setup.FROLI_QUERY_STAGES", tuple(
                    (*stage[:3], 60.0) for stage in FROLI_QUERY_STAGES
                )),
                patch("custom_components.adjustable_bed.beds.vibradorm.froli_setup._FROLI_UNSUBSCRIBE_WAIT_SECONDS", 0.05),
                patch("custom_components.adjustable_bed.beds.vibradorm.froli_setup.FROLI_CLEANUP_WAIT_SECONDS", 0.05),
            ):
                stack.enter_context(patcher)
            if route == "repair":
                assert await coordinator.async_connect()
                bonded = False
                if outcome == "cancel_after_failure":
                    c.client.read_gatt_char.side_effect = RuntimeError("setup failed before temporary unsubscribe")
                await create_pairing_required_issue(hass, ADDRESS, "Bed", entry.entry_id)
                repair = PairingRequiredRepairFlow(ADDRESS, "Bed", entry.entry_id)
                repair.hass = hass
                caller = asyncio.create_task(repair.async_step_confirm({}))
                flow = None
            else:
                flow = new_flow()
                progress = await flow.async_step_manual_pairing({"action": "pair_now"})
                assert progress["type"] == "progress"
                caller = progress["progress_task"]
            await asyncio.wait_for(issued.wait(), 1)
            native_checks = native_read.await_count
            before = outcome == "before_deadline"
            link_drop = outcome.startswith("link_drop_")
            if link_drop:
                disconnected()
                assert backend._bus is bus
                bus.disconnect.assert_not_called()
            if before or outcome in ("noop_disconnect", "retry_disconnect_stall") or changed_profile:
                reply.set_result(response())
            elif outcome in ("cancel", "cancel_after_failure", "link_drop_cancel"):
                caller.cancel()
            elif outcome == "remove":
                assert flow is not None
                flow.async_remove()  # Actual progress-dialog cancellation must not issue a second disconnect.
            cancelled = outcome in ("cancel", "remove", "cancel_after_failure", "link_drop_cancel")
            if cancelled:
                with pytest.raises(asyncio.CancelledError):
                    await asyncio.wait_for(asyncio.shield(caller), 0.5)
            else:
                result = await asyncio.wait_for(asyncio.shield(caller), 0.5)
                if flow is not None:
                    await flow.async_step_pairing_progress()
                    assert flow.operation.result is not None
                    assert flow.operation.result.succeeded is before
                else:
                    assert result["type"] == ("create_entry" if before else "abort")
            if outcome in ("noop_disconnect", "retry_disconnect_stall") or changed_profile:
                assert c.client.disconnect.await_count == 1 and c.client.is_connected
                assert flow is not None and flow._operation_client is None
                assert lock.retained_setup_client is c.client and lock.retained_setup_operation is None
                retry = new_flow()
                if changed_profile:
                    retry._manual_data[const.CONF_VIBRADORM_APP_PROFILE] = "vmat"
                progress = await retry.async_step_manual_pairing({"action": "pair_now"})
                if retry_reply is not None:
                    await asyncio.wait_for(retry_issued.wait(), 1)
                    if changed_profile:
                        # The old Froli client owns this issued RPC even after
                        # the new app changes and BlueZ reports physical loss.
                        disconnected()
                        if outcome.endswith("cancel"):
                            retry.async_remove()
                            with pytest.raises(asyncio.CancelledError):
                                await asyncio.wait_for(asyncio.shield(progress["progress_task"]), 0.3)
                        else:
                            await asyncio.wait_for(asyncio.shield(progress["progress_task"]), 0.3)
                        assert not retry_reply.done() and backend._bus is bus
                        bus.disconnect.assert_not_called()
                        owner = lock.retained_setup_operation
                        assert owner is not None and not owner.done()
                        with pytest.raises(ConnectionError):
                            async with lock:
                                pytest.fail("The prior Froli Disconnect is still outstanding")
                        assert setup_connect.await_count == 1
                        retry_reply.set_result(response())
                        await asyncio.wait_for(asyncio.shield(owner), 1)
                        await asyncio.sleep(0)
                        assert backend._bus is None and lock.retained_setup_client is None
                        assert lock.retained_setup_operation is None
                        assert c.client.disconnect.await_count == 2
                        bus.disconnect.assert_called_once()
                        async with lock:
                            pass
                        return
                    queued_retry = new_flow()
                    queued_progress = await queued_retry.async_step_manual_pairing({"action": "pair_now"})
                    queued_caller = queued_progress["progress_task"]
                    async with asyncio.timeout(0.3):
                        while not lock._lock._waiters:
                            await asyncio.sleep(0)
                    retain = lock.retain_setup_operation

                    def transfer_then_remove(client, operation, cleanup=None):
                        retain(client, operation, cleanup)
                        queued_retry.async_remove()

                    with patch.object(lock, "retain_setup_operation", side_effect=transfer_then_remove):
                        await asyncio.wait_for(asyncio.shield(progress["progress_task"]), 0.3)
                    with pytest.raises(asyncio.CancelledError):
                        await asyncio.wait_for(asyncio.shield(queued_caller), 0.3)
                await asyncio.wait_for(asyncio.shield(progress["progress_task"]), 0.3)
                await retry.async_step_pairing_progress()
                assert retry.operation.result is not None and not retry.operation.result.succeeded
                assert setup_connect.await_count == 1
                with pytest.raises(ConnectionError):
                    async with lock:
                        pytest.fail("A surviving setup client still owns this address")
                if retry_reply is not None:
                    assert not retry_reply.done() and c.client.disconnect.await_count == 2
                    owner = lock.retained_setup_operation
                    assert owner is not None and not owner.done()
                    assert order.count("close") == 1
                    retry_reply.set_result(response())
                    await asyncio.wait_for(asyncio.shield(owner), 1)
                    await asyncio.sleep(0)
                    assert not c.client.is_connected and lock.retained_setup_client is None
                    assert lock.retained_setup_operation is None
                return
            if before:
                assert lock.retained_setup_operation is None and not c.client.is_connected
                assert order.count("Pair_issued") == 1 and order.count("Disconnect_issued") == 1
                assert order.index(pending_member + "_replied") < order.index("close")
                return
            assert not reply.done() and not lock.locked()
            assert not coordinator._command_lock.locked() and not coordinator._lock.locked()
            owner = lock.retained_setup_operation
            assert owner is not None and not owner.done()
            assert lock.retained_setup_client is c.client
            assert "close" not in order and "Disconnect_issued" not in order
            if pending_member in ("StartNotify", "ReadValue"):
                assert stop_count == int(route == "repair")  # Only the retired control subscription.
            assert native_read.await_count == native_checks  # No native verification follows a pending RPC.
            if flow is not None:
                assert flow._operation_client is None  # Guarded-worker cleanup was detached AFTER transfer.
            assert not await asyncio.wait_for(coordinator.async_disconnect(), 0.2)
            assert not await asyncio.wait_for(coordinator.async_pair_now(), 0.2)
            with pytest.raises(ConnectionError):
                async with lock:
                    pytest.fail("The captured native task still owns setup admission")
            retry = new_flow()
            retry_progress = await retry.async_step_manual_pairing({"action": "pair_now"})
            await asyncio.wait_for(asyncio.shield(retry_progress["progress_task"]), 0.3)
            await retry.async_step_pairing_progress()
            assert retry.operation.result is not None and not retry.operation.result.succeeded
            assert setup_connect.await_count == int(route == "initial")
            assert "close" not in order and "Disconnect_issued" not in order
            reply.set_result(response(error=outcome == "dbus_error"))
            await asyncio.wait_for(asyncio.shield(owner), 1)
            await asyncio.sleep(0)
            assert lock.retained_setup_operation is None and lock.retained_setup_client is None
            assert not c.client.is_connected
            replied = pending_member + "_replied"
            if link_drop:
                assert "close" not in order and "Disconnect_issued" not in order
                assert c.client.disconnect.await_count == 1
                assert backend._bus is None
                bus.disconnect.assert_called_once()
                bus.wait_for_disconnect.assert_awaited_once()
                assert caller.done() and reply.done()
                async with lock:
                    pass
                return
            assert order.index(replied) < order.index("close") < order.index("Disconnect_issued")
            assert order.count("Disconnect_issued") == 1
            if member != "Pair":
                assert "Pair_issued" not in order
            if pending_member in ("StartNotify", "ReadValue"):
                stop_index = max(i for i, value in enumerate(order) if value == "StopNotify_issued")
                assert order.index(replied) < stop_index < order.index("close")
            assert caller.done() and owner.done() and reply.done()
    finally:
        if not reply.done():
            reply.set_result(response())
        if retry_reply is not None and not retry_reply.done():
            retry_reply.set_result(response())
        if caller is not None:
            await asyncio.gather(caller, return_exceptions=True)
        if queued_caller is not None:
            await asyncio.gather(queued_caller, return_exceptions=True)
        pending = lock.retained_setup_operation or owner
        if pending is not None:
            await asyncio.gather(pending, return_exceptions=True)
        for flow in flows:
            flow.async_remove()
        c.client.is_connected = backend._is_connected = False
        await coordinator.async_shutdown()
        await hass.async_block_till_done()
        gc.collect()
        await asyncio.sleep(0)
        loop.set_exception_handler(prior_exception_handler)
        assert not loop_errors


@pytest.mark.parametrize("startup", [True, False], ids=["startup", "live_repair"])
async def test_public_pairing_rejects_bluez_noop_disconnect_while_captured_client_reports_live(hass, startup):
    from bleak.backends.bluezdbus.client import BleakClientBlueZDBus
    from dbus_fast.constants import MessageType
    from dbus_fast.message import Message

    entry = MockConfigEntry(domain=const.DOMAIN, data=data())
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    coordinator._max_retries = 1
    hass.data.setdefault(const.DOMAIN, {})[entry.entry_id] = coordinator
    c = make_froli()
    lock = async_get_connect_lock(hass, ADDRESS)
    backend = BleakClientBlueZDBus(ADDRESS, bluez={}, timeout=10)
    backend._device_path = "/org/bluez/hci0/dev_11_22_33_44_55_66"
    backend._is_connected = True
    bonded = not startup
    for service in c.client.services:
        for char in service.characteristics:
            char.obj = (backend._device_path + "/char" + str(char.handle), {})

    async def inventory(_address):
        return LocalBondInventory(BluezReadStatus.OK, (LocalBondRecord(
            ADDRESS, backend._device_path, "/org/bluez/hci0", LOCAL.source, bonded=bonded,
        ),))

    async def call(message):
        nonlocal bonded
        if message.member == "Pair":
            bonded = True
        return Message(message_type=MessageType.METHOD_RETURN, reply_serial=1)

    async def write(_char, packet, **_kwargs):
        if packet.hex() == "01a7":
            # Exercise the installed backend's no-op Disconnect return. The
            # captured HA client still reports live; RPC success is no proof.
            backend._bus = None

    bus = MagicMock()
    bus.call = AsyncMock(side_effect=call)
    backend._bus = bus
    manager = MagicMock()
    manager.is_paired.side_effect = lambda _path: bonded
    manager.get_device_address.return_value = ADDRESS
    c.client.pair = AsyncMock(wraps=backend.pair)
    c.client.stop_notify = AsyncMock(wraps=backend.stop_notify)
    c.client.disconnect = AsyncMock(wraps=backend.disconnect)
    c.client.write_gatt_char.side_effect = write
    device = BLEDevice(ADDRESS, "Bed", {"source": LOCAL.source})
    try:
        with (
            patch(PREFIX + "select_adapter", return_value=AdapterSelectionResult(device, LOCAL.source, -50, True, [LOCAL.source])),
            patch(PREFIX + "async_connection_paths", return_value=()),
            patch(PREFIX + "establish_connection", new=AsyncMock(return_value=c.client)) as establish,
            patch(PREFIX + "client_source", return_value=LOCAL.source),
            patch(PREFIX + "async_path_for_source", return_value=LOCAL),
            patch(PREFIX + "close_stale_connections_by_address", new=AsyncMock()),
            patch(PREFIX + "connection_reachability", return_value=None),
            patch("custom_components.adjustable_bed.bond_verification.async_read_local_bonds", new=AsyncMock(side_effect=inventory)),
            patch("bleak.backends.bluezdbus.client.get_global_bluez_manager", new=AsyncMock(return_value=manager)),
        ):
            if startup:
                assert not await coordinator.async_connect()
            else:
                assert await coordinator.async_connect()
                bonded = False
                await create_pairing_required_issue(hass, ADDRESS, "Bed", entry.entry_id)
                flow = PairingRequiredRepairFlow(ADDRESS, "Bed", entry.entry_id)
                flow.hass = hass
                result = await flow.async_step_confirm({})
                assert result["type"] == "abort" and result["reason"] == "pairing_failed"
                assert async_get_issue_registry(hass).async_get_issue(const.DOMAIN, ISSUE_ID)
            assert c.client.disconnect.await_count > 0 and c.client.is_connected
            assert lock.retained_setup_client is c.client and lock.retained_setup_operation is None
            assert not coordinator._link_ready
            assert not await coordinator.async_connect()
            assert establish.await_count == 1  # No separate control link while setup survives.
            assert frames(c) == []
            with pytest.raises(ConnectionError):
                async with lock:
                    pytest.fail("A returned disconnect did not release its client")
    finally:
        c.client.is_connected = backend._is_connected = False
        await coordinator.async_shutdown()


@pytest.mark.parametrize("handoff", ["replacement", "retained_successor", "cancel"])
async def test_public_live_repair_rechecks_captured_client_after_address_wait(hass, handoff):
    entry = MockConfigEntry(domain=const.DOMAIN, data=data())
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    original, successor = make_froli().client, make_froli().client
    original.disconnect = AsyncMock()
    successor.disconnect = AsyncMock()
    coordinator._client = original
    coordinator._connection_path = LOCAL
    lock = async_get_connect_lock(hass, ADDRESS)
    await lock.acquire()
    acquire = lock.acquire
    queued = asyncio.Event()

    async def observe_acquire():
        queued.set()
        await acquire()

    repair = None
    try:
        with (
            patch.object(lock, "acquire", side_effect=observe_acquire),
            patch("custom_components.adjustable_bed.bond_verification.async_read_local_bonds", new=AsyncMock()) as read,
        ):
            repair = asyncio.create_task(coordinator.async_pair_now())
            await asyncio.wait_for(queued.wait(), 1)
            if handoff == "cancel":
                repair.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await repair
                assert lock.locked()  # Cancellation cannot release another task's ownership.
                read.assert_not_awaited()
                original.disconnect.assert_not_awaited()
                successor.disconnect.assert_not_awaited()
                return
            original.is_connected = False
            if handoff == "replacement":
                coordinator._client = successor
            else:
                lock.retain_setup_client(successor)
            lock.release()
            assert not await repair
            read.assert_not_awaited()
            original.disconnect.assert_not_awaited()
            successor.disconnect.assert_not_awaited()
            if handoff == "retained_successor":
                assert lock.retained_setup_client is successor
    finally:
        if lock.locked():
            lock.release()
        if repair is not None:
            await asyncio.gather(repair, return_exceptions=True)
        original.is_connected = successor.is_connected = False
        await coordinator.async_shutdown()


async def test_public_stop_commits_delivered_off_when_caller_is_cancelled(hass):
    entry = MockConfigEntry(domain=const.DOMAIN, data=data())
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    c = make_froli()
    c.client.disconnect = AsyncMock(side_effect=lambda: setattr(c.client, "is_connected", False))
    started, finish = asyncio.Event(), asyncio.Event()
    device = BLEDevice(ADDRESS, "Bed", {"source": LOCAL.source})
    pressing = None

    async def write(_char, _packet, **_kwargs):
        started.set()
        await finish.wait()

    try:
        with (
            patch(PREFIX + "select_adapter", return_value=AdapterSelectionResult(device, LOCAL.source, -50, True, [LOCAL.source])),
            patch(PREFIX + "async_connection_paths", return_value=()),
            patch(PREFIX + "establish_connection", new=AsyncMock(return_value=c.client)),
            patch(PREFIX + "client_source", return_value=LOCAL.source),
            patch(PREFIX + "async_path_for_source", return_value=LOCAL),
            patch(PREFIX + "close_stale_connections_by_address", new=AsyncMock()),
            patch(PREFIX + "connection_reachability", return_value=None),
            patch("custom_components.adjustable_bed.coordinator_bonds.async_verify_native_bond", new=AsyncMock(return_value=native())),
        ):
            assert await coordinator.async_connect()
            controller = coordinator.controller
            assert controller is not None

            async def intensities(controller):
                await controller.set_massage_zone_level(0, 2)
                await controller.set_massage_zone_level(1, 4)

            await coordinator.async_execute_controller_command(
                intensities, skip_disconnect=True, read_positions_after_operation=False,
            )
            stop = ControllerActionButton(coordinator, next(
                spec for spec in controller.controller_button_specs
                if spec.key == "vibradorm_app_massage_off"
            ))
            stop.hass = hass
            c.client.write_gatt_char.side_effect = write
            pressing = asyncio.create_task(stop.async_press())
            await asyncio.wait_for(started.wait(), 1)
            pressing.cancel()
            await asyncio.sleep(0)
            assert not pressing.done()  # The issued OFF still owns the command lane.
            finish.set()
            with pytest.raises(asyncio.CancelledError):
                await pressing
            assert (int(all_frames(c)[-1][:4], 16) & 0x7FFF) == 0x1034
            assert coordinator.controller_state[MASSAGE_ZONES[0]] == 0
            assert coordinator.controller_state[MASSAGE_ZONES[1]] == 0
            assert coordinator.controller_state[MASSAGE_SPEED] == 1
    finally:
        finish.set()
        if pressing is not None:
            await asyncio.gather(pressing, return_exceptions=True)
        c.client.is_connected = False
        await coordinator.async_shutdown()


@pytest.mark.parametrize("proof", ["native", "proof_lost", "absent", "absent_live", "unavailable", "proxy", "different_adapter"])
@pytest.mark.parametrize("compatibility", [False, True])
async def test_public_connection_and_command_require_actual_route_native_bond(hass, proof, compatibility):
    entry = MockConfigEntry(domain=const.DOMAIN, data=data())
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    coordinator._max_retries = 1
    c = make_froli()
    c.client.pair = AsyncMock()
    actual = OTHER if proof == "different_adapter" else PROXY if proof == "proxy" else LOCAL
    if proof == "different_adapter":
        # A previously proved hci0 bond must not admit the rerouted hci1 link.
        coordinator._persist_bond_flags(established=not compatibility, context=build_bond_context(native()))
    record = LocalBondRecord(
        ADDRESS, "/org/bluez/hci0/dev_11_22_33_44_55_66", "/org/bluez/hci0",
        LOCAL.source, bonded=proof not in ("absent", "absent_live"),
    )
    inventory = LocalBondInventory(
        BluezReadStatus.UNAVAILABLE if proof == "unavailable" else BluezReadStatus.OK, (record,),
    )

    async def connect(*_args, **_kwargs):
        if compatibility and "pair" in _kwargs:
            raise TypeError("pair keyword is unsupported")
        c.client.is_connected = True
        return c.client

    async def disconnect():
        if proof != "absent_live":
            c.client.is_connected = False

    c.client.disconnect = AsyncMock(side_effect=disconnect)
    device = BLEDevice(ADDRESS, "Bed", {"source": LOCAL.source})
    async def execute(controller):
        await controller.set_mood_color((18, 52, 86))

    command = AsyncMock(side_effect=execute)
    try:
        with (
            patch(PREFIX + "select_adapter", return_value=AdapterSelectionResult(device, LOCAL.source, -50, True, [LOCAL.source])),
            patch(PREFIX + "async_connection_paths", return_value=()),
            patch(PREFIX + "establish_connection", new=AsyncMock(side_effect=connect)) as establish,
            patch(PREFIX + "client_source", return_value=actual.source),
            patch(PREFIX + "async_path_for_source", return_value=actual),
            patch(PREFIX + "close_stale_connections_by_address", new=AsyncMock()),
            patch(PREFIX + "connection_reachability", return_value=None),
            patch("custom_components.adjustable_bed.bond_verification.async_read_local_bonds", new=AsyncMock(return_value=inventory)) as read,
            patch.object(coordinator, "_async_raise_pairing_issue", new=AsyncMock()),
        ):
            admitted = proof in ("native", "proof_lost")
            assert await coordinator.async_connect() is admitted
            assert coordinator._link_ready is admitted
            assert frames(c) == []  # Froli never borrows VMAT setup writes.
            if proof == "proof_lost":
                read.return_value = LocalBondInventory(BluezReadStatus.UNAVAILABLE)
                assert not await coordinator.async_pair_now()
                assert not coordinator._link_ready
                admitted = False
            with nullcontext() if admitted else pytest.raises(ConnectionError):
                await coordinator.async_execute_controller_command(
                    command, skip_disconnect=True, read_positions_after_operation=False,
                )
            assert command.await_count == int(admitted)
            assert frames(c) == (["10770100123456"] if admitted else [])
            if proof == "absent_live":
                assert establish.await_count == (2 if compatibility else 1)
                assert coordinator.client is c.client and c.client.is_connected
                assert async_get_connect_lock(hass, ADDRESS).retained_setup_client is c.client
                assert not await coordinator.async_ensure_connected()
            if proof == "proxy":
                read.assert_not_awaited()
            else:
                assert coordinator.last_bond_evidence.owner.source == actual.source
    finally:
        c.client.is_connected = False
        await coordinator.async_shutdown()


@pytest.mark.parametrize("route,outcome", [
    (route, outcome)
    for route in ("loaded", "reload", "loaded_live")
    for outcome in ("native", "absent", "absent_live", "absent_error", "proxy", "different_adapter", "unavailable", "reload_false", "reload_error", "reload_cancel", "marker_only", "save_failed", "save_stale", "saved_owner_changed", "save_raise", "cancel", "cancel_save_raise")
    if (
        route == "reload"
        or route == "loaded" and outcome not in ("reload_false", "reload_error", "reload_cancel", "marker_only")
        or route == "loaded_live" and outcome in ("native", "absent", "absent_live", "absent_error", "unavailable", "cancel")
    )
])
async def test_public_pairing_repair_uses_native_runtime_and_retains_failed_links(hass, route, outcome):
    entry_data = data()
    if outcome == "save_stale":
        entry_data.update({const.CONF_BLE_BOND_ESTABLISHED: True, "ble_bond_context": build_bond_context(native(OTHER))})
    entry = MockConfigEntry(domain=const.DOMAIN, data=entry_data)
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    coordinator._max_retries = 1
    c = make_froli()
    c.client.pair = AsyncMock()
    actual = PROXY if outcome == "proxy" else OTHER if outcome == "different_adapter" else LOCAL
    inventory = LocalBondInventory(
        BluezReadStatus.UNAVAILABLE if outcome == "unavailable" else BluezReadStatus.OK,
        (LocalBondRecord(
            ADDRESS, "/org/bluez/hci0/dev_11_22_33_44_55_66", "/org/bluez/hci0",
            LOCAL.source, bonded=not outcome.startswith("absent"),
        ),),
    )

    async def connect(*_args, **_kwargs):
        c.client.is_connected = True
        return c.client

    async def disconnect():
        if outcome == "absent_error":
            raise BleakError("disconnect failed")
        if outcome != "absent_live":
            c.client.is_connected = False

    c.client.disconnect = AsyncMock(side_effect=disconnect)
    if route in ("loaded", "loaded_live"):
        hass.data.setdefault(const.DOMAIN, {})[entry.entry_id] = coordinator

    def restore_other_saved_owner():
        hass.config_entries.async_update_entry(entry, data={
            **entry.data, const.CONF_BLE_BOND_ESTABLISHED: True,
            "ble_bond_context": build_bond_context(native(OTHER)),
        })

    pair_now = coordinator.async_pair_now

    async def pair_then_change_saved_owner():
        result = await pair_now()
        restore_other_saved_owner()
        return result

    async def reload(entry_id):
        assert entry_id == entry.entry_id
        if outcome == "reload_error":
            raise RuntimeError("setup failed")
        if outcome == "marker_only":
            hass.config_entries.async_update_entry(entry, data={**entry.data, const.CONF_BLE_BOND_ESTABLISHED: True})
            return True
        connected = await coordinator.async_connect()
        if connected:
            hass.data.setdefault(const.DOMAIN, {})[entry.entry_id] = coordinator
        # Native verification cannot consume the repair's issue before reload
        # has reported whether the entry actually completed setup.
        assert async_get_issue_registry(hass).async_get_issue(const.DOMAIN, ISSUE_ID)
        if outcome == "reload_cancel":
            raise asyncio.CancelledError
        if outcome == "saved_owner_changed":
            restore_other_saved_owner()
        return connected and outcome != "reload_false"

    flow = PairingRequiredRepairFlow(ADDRESS, "Bed", entry.entry_id)
    flow.hass = hass
    device = BLEDevice(ADDRESS, "Bed", {"source": LOCAL.source})
    try:
        with (
            patch(PREFIX + "select_adapter", return_value=AdapterSelectionResult(device, LOCAL.source, -50, True, [LOCAL.source])),
            patch(PREFIX + "async_connection_paths", return_value=()),
            patch(PREFIX + "establish_connection", new=AsyncMock(side_effect=connect)) as establish,
            patch(PREFIX + "client_source", return_value=actual.source),
            patch(PREFIX + "async_path_for_source", return_value=actual),
            patch(PREFIX + "close_stale_connections_by_address", new=AsyncMock()),
            patch(PREFIX + "connection_reachability", return_value=None),
            patch("custom_components.adjustable_bed.bond_verification.async_read_local_bonds", new=AsyncMock(return_value=inventory)) as read,
            patch.object(coordinator, "_async_raise_pairing_issue", new=AsyncMock()),
            patch.object(hass.config_entries, "async_reload", new=AsyncMock(side_effect=reload)) as reload_mock,
            patch("bleak_retry_connector.establish_connection", new=AsyncMock()) as throwaway,
            patch.object(coordinator, "_async_persist_config", return_value=None) if outcome in ("save_failed", "save_stale") else nullcontext(),
            patch.object(coordinator, "_async_persist_config", side_effect=RuntimeError("save failed")) if outcome in ("save_raise", "cancel_save_raise") else nullcontext(),
            patch.object(coordinator, "async_pair_now", side_effect=pair_then_change_saved_owner) if outcome == "saved_owner_changed" else nullcontext(),
        ):
            if route == "loaded_live":
                read.return_value = LocalBondInventory(BluezReadStatus.OK, (
                    LocalBondRecord(
                        ADDRESS, "/org/bluez/hci0/dev_11_22_33_44_55_66", "/org/bluez/hci0",
                        LOCAL.source, bonded=True,
                    ),
                ))
                assert await coordinator.async_connect()
                read.return_value = inventory
            await create_pairing_required_issue(hass, ADDRESS, "Bed", entry.entry_id)
            cancelled = outcome in ("cancel", "cancel_save_raise", "reload_cancel")
            if outcome.startswith("cancel"):
                read.side_effect = asyncio.CancelledError
            with pytest.raises(asyncio.CancelledError) if cancelled else nullcontext():
                result = await flow.async_step_confirm({})
                assert result["type"] == ("create_entry" if outcome == "native" else "abort")
                if outcome != "native":
                    assert result["reason"] == "pairing_failed"
            assert bool(async_get_issue_registry(hass).async_get_issue(const.DOMAIN, ISSUE_ID)) is (outcome != "native")
            throwaway.assert_not_awaited()
            assert reload_mock.await_count == int(route == "reload")
            if outcome == "native":
                assert read.await_count > 0
                assert entry.data[const.CONF_BLE_BOND_ESTABLISHED]
                assert entry.data["ble_bond_context"]["evidence_kind"] == "native_os_state"
                assert entry.data["ble_bond_context"]["source"] == actual.source
            elif outcome in ("save_stale", "saved_owner_changed"):
                assert entry.data["ble_bond_context"] == build_bond_context(native(OTHER))
            elif outcome not in ("reload_false", "reload_cancel", "marker_only"):
                assert not entry.data.get(const.CONF_BLE_BOND_ESTABLISHED, False)
            assert frames(c) == []  # No control or VMAT-only setup writes.
            if route == "loaded_live":
                establish.assert_awaited_once()
                if outcome != "native":
                    assert not coordinator._link_ready
                    command = AsyncMock()
                    if outcome == "cancel":
                        assert async_get_connect_lock(hass, ADDRESS).retained_setup_client is c.client
                        c.client.disconnect = AsyncMock()  # Native link survives cleanup.
                    with pytest.raises(ConnectionError):
                        await coordinator.async_execute_controller_command(command)
                    command.assert_not_awaited()
                    assert frames(c) == []
            if outcome in ("absent_live", "absent_error"):
                establish.assert_awaited_once()
                assert coordinator.client is c.client and c.client.is_connected
                assert async_get_connect_lock(hass, ADDRESS).retained_setup_client is c.client
                with pytest.raises(ConnectionError):
                    async with async_get_connect_lock(hass, ADDRESS):
                        pytest.fail("Repair must retain a surviving setup link")
                await coordinator.async_shutdown()
                assert async_get_connect_lock(hass, ADDRESS).retained_setup_client is c.client
                with pytest.raises(ConnectionError):
                    async with async_get_connect_lock(hass, ADDRESS):
                        pytest.fail("Shutdown cannot abandon the surviving repair link")
            if outcome == "reload_cancel":
                c.client.disconnect = AsyncMock(side_effect=BleakError("still live"))
                await coordinator.async_shutdown()
                assert async_get_connect_lock(hass, ADDRESS).retained_setup_client is c.client
    finally:
        c.client.is_connected = False
        await coordinator.async_shutdown()


@pytest.mark.parametrize("proof", ["absent", "save_failed", "cancel"])
@pytest.mark.parametrize("cleanup", ["noop", "error", "cancel"])
async def test_fallback_failure_retains_address_before_queued_public_connect(hass, proof, cleanup):
    entry = MockConfigEntry(domain=const.DOMAIN, data=data())
    entry.add_to_hass(hass)
    coordinator, competing = (AdjustableBedCoordinator(hass, entry) for _ in range(2))
    coordinator._max_retries = competing._max_retries = 1
    c = make_froli()
    lock = async_get_connect_lock(hass, ADDRESS)
    queued = asyncio.Event()
    waiters: list[asyncio.Task[bool]] = []
    acquire = lock.acquire

    async def acquire_with_queue_observation():
        if waiters and asyncio.current_task() is waiters[0]:
            queued.set()
        return await acquire()

    async def inventory(_address):
        assert lock.locked()
        if not waiters:
            waiters.append(asyncio.create_task(competing.async_connect()))
            await asyncio.wait_for(queued.wait(), 1)
        if proof == "cancel":
            raise asyncio.CancelledError
        return LocalBondInventory(BluezReadStatus.OK, (
            LocalBondRecord(
                ADDRESS, "/org/bluez/hci0/dev_11_22_33_44_55_66", "/org/bluez/hci0",
                LOCAL.source, bonded=proof != "absent",
            ),
        ))

    async def connect(*_args, **kwargs):
        if "pair" in kwargs:
            raise TypeError("pair keyword is unsupported")
        c.client.is_connected = True
        return c.client

    async def disconnect():
        if cleanup == "error":
            raise BleakError("disconnect failed")
        if cleanup == "cancel":
            raise asyncio.CancelledError

    c.client.disconnect = AsyncMock(side_effect=disconnect)
    device = BLEDevice(ADDRESS, "Bed", {"source": LOCAL.source})
    try:
        with (
            patch.object(lock, "acquire", side_effect=acquire_with_queue_observation),
            patch(PREFIX + "select_adapter", return_value=AdapterSelectionResult(device, LOCAL.source, -50, True, [LOCAL.source])),
            patch(PREFIX + "async_connection_paths", return_value=()),
            patch(PREFIX + "establish_connection", new=AsyncMock(side_effect=connect)) as establish,
            patch(PREFIX + "client_source", return_value=LOCAL.source),
            patch(PREFIX + "async_path_for_source", return_value=LOCAL),
            patch(PREFIX + "close_stale_connections_by_address", new=AsyncMock()),
            patch(PREFIX + "connection_reachability", return_value=None),
            patch("custom_components.adjustable_bed.bond_verification.async_read_local_bonds", new=AsyncMock(side_effect=inventory)),
            patch.object(coordinator, "_async_raise_pairing_issue", new=AsyncMock()),
            patch.object(coordinator, "_async_persist_config", return_value=None) if proof == "save_failed" else nullcontext(),
        ):
            cancelled = proof == "cancel" or cleanup == "cancel"
            with pytest.raises(asyncio.CancelledError) if cancelled else nullcontext():
                assert not await coordinator.async_connect()
            assert len(waiters) == 1
            assert not await waiters[0]
            assert establish.await_count == 2  # Only the first caller's two routes.
            assert lock.retained_setup_client is c.client
            assert not coordinator._link_ready and not competing._link_ready
            assert frames(c) == []
    finally:
        c.client.is_connected = False
        for waiter in waiters:
            await waiter
        c.client.disconnect = AsyncMock()
        await coordinator.async_shutdown()
        await competing.async_shutdown()


@pytest.mark.parametrize("cleanup", ["normal", "error", "noop", "cancel", "closed_error"])
async def test_setup_only_succeeds_after_observed_disconnect_and_retains_survivor(hass, cleanup):
    flow = AdjustableBedConfigFlow()
    flow.context, flow.hass, flow._manual_data = {}, hass, data()
    c = make_froli()
    c.client.pair = AsyncMock()

    async def disconnect():
        if cleanup == "error":
            raise BleakError("disconnect failed")
        if cleanup == "cancel":
            raise asyncio.CancelledError
        if cleanup != "noop":
            c.client.is_connected = False
        if cleanup == "closed_error":
            raise BleakError("closed before RPC failed")

    c.client.disconnect = AsyncMock(side_effect=disconnect)
    unknown = BondEvidence(BondVerificationStatus.INCONCLUSIVE, BondOwner.from_path(LOCAL), "native", "now")
    expected = BleakError if cleanup == "error" else ConnectionError if cleanup == "noop" else asyncio.CancelledError if cleanup == "cancel" else None
    prefix = "custom_components.adjustable_bed.config_flow."
    try:
        with (
            patch("bleak_retry_connector.establish_connection", new=AsyncMock(return_value=c.client)),
            patch(prefix + "async_predict_path", return_value=PathPrediction(LOCAL, (LOCAL,))),
            patch(prefix + "client_source", return_value=LOCAL.source),
            patch(prefix + "async_path_for_source", return_value=LOCAL),
            patch(prefix + "async_verify_native_bond", new=AsyncMock(side_effect=[unknown, native()])),
            pytest.raises(expected) if expected else nullcontext(),
        ):
            result = await flow._attempt_pairing_with_capture(
                ADDRESS, request_bond=True, track_for_flow_cleanup=True,
                device=BLEDevice(ADDRESS, "Bed", {}), preferred_adapter="auto",
            )
            assert result.proves_bond
        surviving = cleanup in ("error", "noop", "cancel")
        assert c.client.is_connected is surviving
        assert async_get_connect_lock(hass, ADDRESS).retained_setup_client is (c.client if surviving else None)
        assert flow._operation_client is None  # Failed/pending Froli links transfer to the shared owner.
        assert frames(c) == []
        if surviving:
            flow.async_track_client(None)
            assert async_get_connect_lock(hass, ADDRESS).retained_setup_client is c.client
            with pytest.raises(ConnectionError):
                async with async_get_connect_lock(hass, ADDRESS):
                    pytest.fail("A surviving setup owner must block another connection")
    finally:
        c.client.is_connected = False


async def _exercise_froli_light_unload(hass, remote, action, outcome, *, lifecycle="shutdown"):
    from dataclasses import asdict, replace

    from homeassistant.config_entries import ConfigEntryState

    from custom_components.adjustable_bed import _async_update_listener
    from custom_components.adjustable_bed.beds.vibradorm.app import VibradormAppController
    from custom_components.adjustable_bed.controller_factory import create_controller

    entry_data = _vibradorm_app_data({
        "address": ADDRESS, const.CONF_BED_TYPE: const.BED_TYPE_VIBRADORM_APP,
        const.CONF_VIBRADORM_APP_PROFILE: "froli",
    }, {const.CONF_VIBRADORM_VMAT_REMOTE: remote})
    entry = MockConfigEntry(domain=const.DOMAIN, data=entry_data)
    entry.add_to_hass(hass)
    if lifecycle != "shutdown":
        entry.mock_state(hass, ConfigEntryState.LOADED)
        hass.config.components.add(const.DOMAIN)
        entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    coordinator = AdjustableBedCoordinator(hass, entry)
    hass.data.setdefault(const.DOMAIN, {})[entry.entry_id] = coordinator
    client = make_froli(remote).client
    coordinator._client = client
    coordinator._link_ready = True
    controller = await create_controller(coordinator, const.BED_TYPE_VIBRADORM_APP, None, client)
    assert isinstance(controller, VibradormAppController)
    coordinator._controller = controller
    controller.profile = replace(controller.profile, packet_gap_s=0)
    client.disconnect = AsyncMock(side_effect=lambda: setattr(client, "is_connected", False))
    issued, finish, entered, invalidated = (asyncio.Event() for _ in range(4))
    commands = {
        "level": lambda c: c.set_light_level(4),
        "off": lambda c: c.lights_off(),
        "toggle": lambda c: c.lights_toggle(),
        "palette": lambda c: c.set_mood_palette(list(c.mood_palette)[1]),
        "color": lambda c: c.set_mood_color((18, 52, 86)),
        "effect": lambda c: c.set_mood_effect(c.profile.mood_effects[1]),
        "speed": lambda c: c.set_mood_speed(3),
    }

    async def command(c):
        entered.set()
        await commands[action](c)

    async def write(*_args, **_kwargs):
        issued.set()
        await finish.wait()
        if outcome == "failed":
            raise OSError("light write failed")

    cancel = coordinator.command_scheduler._cancel_matching

    def observe_cancel(*args, **kwargs):
        cancel(*args, **kwargs)
        invalidated.set()

    running = shutdown = None
    locked = False
    try:
        with (
            patch.object(coordinator, "async_ensure_connected", new=AsyncMock(return_value=True)),
            patch.object(hass.config_entries, "async_unload_platforms_or_raise", new=AsyncMock()),
            patch.object(hass.config_entries, "async_setup", new=AsyncMock(return_value=True)) as setup,
        ):
            async def initialize(c):
                await c.set_light_level(3)
                await c.set_mood_palette(next(iter(c.mood_palette)))
            await coordinator.async_execute_controller_command(
                initialize, skip_disconnect=True, read_positions_after_operation=False,
            )
            old_floor = asdict(coordinator.vibradorm_app_session_intent.floor)
            old_mood = dict(coordinator.vibradorm_app_session_intent.mood)
            expected_floor, expected_mood = dict(old_floor), dict(old_mood)
            if outcome == "sent":
                if action == "level":
                    expected_floor["level"] = 4
                elif action in ("off", "toggle"):
                    expected_floor.update(level=0, default_level=3)
                else:
                    key, value = {
                        "palette": ("palette", list(controller.mood_palette)[1]),
                        "color": ("color", "#123456"),
                        "effect": ("effect", controller.profile.mood_effects[1]),
                        "speed": ("speed", 3),
                    }[action]
                    expected_mood[key] = value
                    if key == "color":
                        expected_mood.pop("palette", None)
            client.write_gatt_char.reset_mock()
            client.write_gatt_char.side_effect = write
            if outcome == "unsent":
                await controller._ble_lock.acquire()
                locked = True
            running = asyncio.create_task(coordinator.async_execute_controller_command(
                command, skip_disconnect=True, read_positions_after_operation=False,
            ))
            await asyncio.wait_for(entered.wait(), 1)
            if outcome != "unsent":
                await asyncio.wait_for(issued.wait(), 1)
            with patch.object(coordinator.command_scheduler, "_cancel_matching", side_effect=observe_cancel):
                unload = (
                    coordinator.async_shutdown() if lifecycle == "shutdown" else
                    hass.config_entries.async_unload(entry.entry_id) if lifecycle == "unload" else
                    hass.config_entries.async_reload(entry.entry_id)
                )
                shutdown = asyncio.create_task(unload)
                await asyncio.wait_for(invalidated.wait(), 1)
                assert asdict(coordinator.vibradorm_app_session_intent.floor) == old_floor
                assert coordinator.vibradorm_app_session_intent.mood == old_mood
                if locked:
                    controller._ble_lock.release()
                    locked = False
                else:
                    assert not shutdown.done()
                finish.set()
                await asyncio.wait_for(shutdown, 1)
            result, = await asyncio.gather(running, return_exceptions=True)
            if outcome == "failed":
                assert isinstance(result, OSError)
            else:
                assert result is None  # The public scheduler retires shutdown commands normally.
            await hass.async_block_till_done()
            assert setup.await_count == int(lifecycle == "reload")
            if lifecycle != "shutdown":
                # A previously queued listener can also arrive after unload.
                await _async_update_listener(hass, entry)
                await hass.async_block_till_done()
                assert setup.await_count == int(lifecycle == "reload")
        assert client.write_gatt_char.await_count == (0 if outcome == "unsent" else 1)
        rebuilt_runtime = AdjustableBedCoordinator(hass, entry)
        rebuilt = await create_controller(rebuilt_runtime, const.BED_TYPE_VIBRADORM_APP, None, client)
        assert isinstance(rebuilt, VibradormAppController)
        assert asdict(rebuilt_runtime.vibradorm_app_session_intent.floor) == expected_floor
        assert rebuilt.protocol_diagnostics["mood_intent"] == expected_mood
        if action in ("off", "toggle") and outcome == "sent":
            assert entry.data[const.CONF_VIBRADORM_FLOOR_DEFAULT] == 3
    finally:
        finish.set()
        if locked:
            controller._ble_lock.release()
        await asyncio.gather(*(task for task in (running, shutdown) if task is not None), return_exceptions=True)
        await coordinator.async_shutdown()


@pytest.mark.parametrize("remote,action,outcome", [
    (remote, action, "sent")
    for remote in ("02", "03")
    for action in ("level", "off", "toggle", "palette", "color", "effect", "speed")
] + [("03", action, outcome)
     for action in ("level", "palette") for outcome in ("failed", "unsent")])
async def test_unload_retains_only_delivered_froli_light_settings(hass, remote, action, outcome):
    await _exercise_froli_light_unload(hass, remote, action, outcome)


@pytest.mark.parametrize("lifecycle", ["unload", "reload"])
@pytest.mark.parametrize("remote", ["02", "03"])
@pytest.mark.parametrize("action", ["off", "toggle"])
async def test_delivered_froli_off_does_not_restart_a_home_assistant_unload(hass, lifecycle, remote, action):
    await _exercise_froli_light_unload(hass, remote, action, "sent", lifecycle=lifecycle)
