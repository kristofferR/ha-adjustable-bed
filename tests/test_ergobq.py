"""Production session, gesture cleanup, native controls and complete action records."""

import asyncio
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.beds.ergobq.controller import (
    MASSAGE_MODE,
    POSITIONS,
    ErgoBQController,
)
from custom_components.adjustable_bed.codec import ergobq as codec
from custom_components.adjustable_bed.controller_state import ControllerState
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.profiles import ergobq as app
from custom_components.adjustable_bed.redaction import REDACTED, redact_bundle
from tests.error_helpers import raises_key
from tests.hold_lease_wire import virtual_clock


async def bed(*, serial="", authorized=True, entry_data=None, current=False):
    write = SimpleNamespace(
        uuid=codec.WRITE, properties=["write-without-response"], max_write_without_response_size=244
    )
    notify = SimpleNamespace(uuid=codec.NOTIFY, properties=["notify"])
    service = SimpleNamespace(characteristics=[write, notify])
    services = MagicMock()
    services.get_service.return_value = service
    services.__iter__.return_value = iter([service])
    client = SimpleNamespace(
        is_connected=True,
        mtu_size=247,
        services=services,
        write_gatt_char=AsyncMock(),
        start_notify=AsyncMock(),
        stop_notify=AsyncMock(),
        disconnect=AsyncMock(),
    )
    state = ControllerState()
    background = []

    def spawn(_hass, operation, *, name, **_kwargs):
        task = asyncio.create_task(operation, name=name)
        background.append(task)
        return task

    async def disconnect(*, expected_session):
        if expected_session():
            await client.disconnect()
            return True
        return False

    async def run_query(operation, *, run_if, **_kwargs):
        if run_if():
            await operation(c)

    co = SimpleNamespace(
        client=client,
        hass=None,
        connection_generation=1,
        background=background,
        async_disconnect=AsyncMock(side_effect=disconnect),
        async_execute_controller_query=AsyncMock(side_effect=run_query),
        address="AA:BB:CC:DD:EE:FF",
        name="ErgoBQ",
        entry=SimpleNamespace(
            data={
                "product_type": "txbazdssmqcnndfc", app.SERIAL: serial, app.STAMP: "12",
                **(entry_data or {}),
            },
            async_create_background_task=spawn,
        ),
        cancel_command=asyncio.Event(),
        record_command_trace=MagicMock(),
        handle_controller_state_update=lambda key, value: state.update({key: value}),
        handle_controller_state_updates=lambda *updates: state.update(
            (u.key, u.value) for u in updates
        ),
    )
    c = co.controller = ErgoBQController(co, current=current)
    c.profile = replace(c.profile, notify_settle=0, retry_delay=0, feature_delay=0, state_delay=0)
    await c.start_notify()
    c._authorized = authorized
    receive = client.start_notify.call_args.args[1]
    return c, co, client, receive, state


def frames(client):
    return [call.args[1].hex() for call in client.write_gatt_char.call_args_list]


async def test_authentication_gate_and_no_invented_query_ack():
    c, co, client, receive, _ = await bed(authorized=False)
    with pytest.raises(ConnectionError):
        await c.preset_flat()

    written = []

    async def send(_char, data, **_kwargs):
        packet = codec.parse_frame(data)
        written.append((packet.command, asyncio.get_running_loop().time()))
        if packet.command == 3:
            receive(None, bytearray(codec.frame(3, b"")))  # Empty payload cannot authorize.
            assert not c._authorized
            receive(None, bytearray(codec.frame(3, b"\x01")))

    client.write_gatt_char.side_effect = send
    session = SimpleNamespace(is_current=lambda: True)
    c.profile = replace(c.profile, feature_delay=app.PROFILE.feature_delay, state_delay=app.PROFILE.state_delay)
    with virtual_clock():
        await c.async_after_connect(session)
    assert c._authorized
    start = written[0][1]
    assert [(command, time - start) for command, time in written] == [
        (3, 0), (12, 0), (0, 0.5), (2, 2),
    ]
    auth_trace = co.record_command_trace.call_args_list[0].kwargs["payload"]
    assert auth_trace["hex"] == REDACTED


async def test_auth_rejection_and_timeout_fail_closed():
    c, _, client, receive, _ = await bed(authorized=False)
    client.write_gatt_char.side_effect = lambda *_a, **_k: receive(
        None, bytearray(codec.frame(3, b"\x00"))
    )
    with pytest.raises(ConnectionError, match="rejected"):
        await c.async_after_connect(SimpleNamespace(is_current=lambda: True))
    c.profile = replace(c.profile, auth_timeout=0.01)
    client.write_gatt_char.side_effect = None
    with pytest.raises(TimeoutError):
        await c.async_after_connect(SimpleNamespace(is_current=lambda: True))
    assert not c._authorized


async def test_command_owned_startup_checks_its_caller_before_gatt():
    c, co, client, _, _ = await bed(authorized=False)
    co.cancel_command.set()
    with patch(
        "custom_components.adjustable_bed.beds.ergobq.controller.current_command_context",
        return_value=SimpleNamespace(cancel_event=co.cancel_command),
    ), pytest.raises(asyncio.CancelledError):
        await c.async_after_connect(SimpleNamespace(is_current=lambda: True))
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("current", [False, True], ids=["legacy", "1.9"])
async def test_drop_recovers_after_one_second_and_reauthenticates_without_replaying_stop(
    hass, mock_coordinator_connected, mock_bleak_client, mock_establish_connection, current,
):
    entry = MockConfigEntry(domain=const.DOMAIN, data={
        "address": "AA:BB:CC:DD:EE:FF", "bed_type": const.BED_TYPE_ERGOBQ,
        "product_type": "txbazdssmqcnndfc", app.STAMP: "12",
        const.CONF_CONNECTION_MODE: const.CONNECTION_MODE_IDLE,
        **({const.CONF_PROTOCOL_VARIANT: const.ERGOBQ_VARIANT_1_9} if current else {}),
    })
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    client = mock_bleak_client
    tx = SimpleNamespace(uuid=codec.WRITE, properties=["write"], descriptors=[], handle=1)
    rx = SimpleNamespace(uuid=codec.NOTIFY, properties=["notify"], descriptors=[], handle=2)
    service = SimpleNamespace(uuid=codec.SERVICE, characteristics=[tx, rx])
    client.services = MagicMock()
    client.services.__iter__.return_value = [service]
    client.services.get_service.side_effect = {codec.SERVICE: service}.get
    client.start_notify = AsyncMock()
    client.stop_notify = AsyncMock()
    client.mtu_size = 247

    async def write(_char, packet, **_kwargs):
        _, receive = client.start_notify.await_args.args
        if packet == codec.auth("12"):
            receive(rx, bytearray.fromhex("55aa00030001011bc6"))
        elif current and packet == codec.frame(2):
            report = codec.frame(5, codec.enumeration(9, 0).encode() + codec.number(1, 20).encode())
            asyncio.get_running_loop().call_later(0.050, receive, rx, bytearray(report))

    client.write_gatt_char = AsyncMock(side_effect=write)
    try:
        with virtual_clock():
            assert await coordinator.async_connect()
            lost_at = hass.loop.time()
            client.is_connected = False
            coordinator._on_disconnect(client)
            timer = coordinator._reconnect_timer
            assert timer is not None
            assert timer.when() - lost_at == pytest.approx(1, abs=0.03)
            with pytest.raises(BedNotConnectedError):
                await coordinator.async_stop_command()
            assert mock_establish_connection.await_count == 1
            timer.cancel()
            coordinator._schedule_auto_reconnect()
            recovery = coordinator._reconnect_task
            assert recovery is not None
            await recovery
            assert coordinator.is_connected
            assert mock_establish_connection.await_count == 2
            assert [codec.parse_frame(bytes.fromhex(frame)).command for frame in frames(client)] == [
                3, 12, 0, 2, 3, 12, 0, 2,
            ]
            if current:
                assert coordinator.controller_state.get(POSITIONS[1]) is None
                await coordinator.async_execute_controller_command(lambda c: c.move_head_up())
                assert frames(client)[-1] == codec.publish((codec.number(1, 21),)).hex()
    finally:
        await coordinator.async_shutdown()


async def test_cancel_inflight_start_settles_before_original_session_release():
    c, co, client, _, _ = await bed()
    writing, finish = asyncio.Event(), asyncio.Event()

    async def send(_char, data, **_kwargs):
        if codec.parse_frame(data).payload[0] == 1:
            writing.set()
            await finish.wait()

    client.write_gatt_char.side_effect = send
    task = asyncio.create_task(c.hold_control("1_up", 60000))
    await writing.wait()
    task.cancel()
    await asyncio.sleep(0)
    assert len(frames(client)) == 1
    finish.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert frames(client)[-1] == "55aa000400050501000101813c"
    assert len(frames(client)) == 2


async def test_stalled_start_is_bounded_and_releases_without_external_completion():
    c, co, client, _, _ = await bed()
    c.profile = replace(c.profile, write_timeout=0.01, retry_delay=0, attempts=2)
    stalled = asyncio.Event()
    cancelled_writes = 0

    async def send(_char, data, **_kwargs):
        nonlocal cancelled_writes
        if codec.parse_frame(data).payload[0] == 1:
            try:
                await stalled.wait()
            finally:
                cancelled_writes += 1

    client.write_gatt_char.side_effect = send
    task = asyncio.create_task(c.hold_control("1_up", 1000))
    try:
        done, _ = await asyncio.wait({task}, timeout=0.5)
        assert task in done
        with pytest.raises(TimeoutError):
            await task
    finally:
        if not task.done():
            co.cancel_command.set()
            task.cancel()
            stalled.set()
            await asyncio.gather(task, return_exceptions=True)
    assert not stalled.is_set()
    assert cancelled_writes == 2
    assert len(frames(client)) == 3
    assert frames(client)[-1] == "55aa000400050501000101813c"
    assert not c.ble_lock.locked()


async def test_lock_cancellation_and_replaced_link_never_send_or_replay():
    c, co, client, receive, state = await bed()
    await c.ble_lock.acquire()
    task = asyncio.create_task(c.target(1, 15))
    await asyncio.sleep(0)
    co.cancel_command.set()
    c.ble_lock.release()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert frames(client) == []
    co.cancel_command = asyncio.Event()
    await c.ble_lock.acquire()
    task = asyncio.create_task(c.hold_control("1_up", 1000))
    await asyncio.sleep(0)
    co.client = SimpleNamespace(is_connected=True)
    c.ble_lock.release()
    with pytest.raises(ConnectionError):
        await task
    assert frames(client) == []
    receive(None, bytearray(codec.frame(5, codec.number(1, 15).encode())))
    assert state.get(POSITIONS[1]) is None


async def test_submitted_motion_with_failed_callback_still_releases():
    from bleak.exc import BleakError

    c, _, client, _, _ = await bed()

    async def send(_char, data, **_kwargs):
        if codec.parse_frame(data).payload[0] == 1:
            raise BleakError("GATT callback failed after submission")

    client.write_gatt_char.side_effect = send
    with pytest.raises(BleakError):
        await c.hold_control("1_up", 60000)
    assert frames(client)[-1] == "55aa000400050501000101813c"
    assert len(frames(client)) == 4  # Three bounded start attempts and original-session STOP.


async def test_current_reports_drive_targets_light_and_massage_alignment():
    c, _, client, receive, state = await bed(serial="010203040405")
    assert len(c.motor_control_specs) == 4
    assert c.execution.declared == {"hold"}
    report = codec.boolean(18, True).encode() + codec.number(1, 15).encode()
    head = codec.Massage(True, 3, 0, 15)
    report += codec.raw(12, head.encode()).encode() + codec.raw(14, head.encode()).encode()
    receive(None, bytearray(codec.frame(5, report)))
    assert state[POSITIONS[1]] == 15 and state[MASSAGE_MODE["head"]] == "wave"
    await c.change_massage("head", "intensity", 4)
    assert list(codec.parse_dps(codec.parse_frame(bytes.fromhex(frames(client)[-1])).payload)) == [
        12,
        14,
    ]
    receive(
        None,
        bytearray(codec.frame(5, codec.raw(14, codec.Massage(True, 2, 0, 15).encode()).encode())),
    )
    await c.change_massage("head", "intensity", 5)
    assert list(codec.parse_dps(codec.parse_frame(bytes.fromhex(frames(client)[-1])).payload)) == [
        12
    ]
    await c.controller_number_specs[0].set_fn(c, 15)
    assert frames(client)[-1] == "55aa00040008010200040000000fc747"
    c.on_disconnect()
    assert state[POSITIONS[1]] is None
    with raises_key("ergobq_massage_state_required"):
        await c.change_massage("head", "intensity", 1)


async def test_metadata_and_unlink_use_their_own_nonempty_response():
    c, _, client, receive, _ = await bed()

    async def sent(_char, data, **_kwargs):
        request = codec.parse_frame(data)
        receive(None, bytearray(b"\x55\xaa"))  # Only the raw notification completes the write wait.
        assert c._write_notification is not None and c._write_notification.done()
        assert all(not waiter.done() for _, waiter in c._waiters)
        receive(None, bytearray(codec.frame(request.command, b"\x01")))

    client.write_gatt_char.side_effect = sent
    await c.metadata()
    await c.unlink()
    assert not c._authorized


@pytest.mark.parametrize("new_generation", [False, True])
async def test_device_unlink_invalidates_control_and_disconnects_only_its_generation(new_generation):
    c, co, client, receive, _ = await bed()
    receive(None, bytearray.fromhex("55aa0003000103da47"))
    with pytest.raises(ConnectionError):
        await c.stop_all()
    if new_generation:
        co.connection_generation += 1
    await asyncio.gather(*co.background)
    assert client.disconnect.await_count == int(not new_generation)
    client.write_gatt_char.assert_not_awaited()


async def test_unlink_timeout_also_invalidates_and_releases_original_link():
    c, _, client, _, _ = await bed()
    c.profile = replace(c.profile, unlink_timeout=0.01)
    with pytest.raises(TimeoutError):
        await c.unlink(3)
    assert not c._authorized
    client.disconnect.assert_awaited_once()


async def test_named_fault_and_partner_reports_remain_typed():
    from custom_components.adjustable_bed.beds.ergobq.controller import (
        FAULT_FLAGS,
        IDENTITY,
        PARTNER_BROADCAST,
        PARTNER_CONNECTED,
    )

    c, _, _, receive, state = await bed()
    body = b"".join(
        dp.encode()
        for dp in (
            codec.raw(31, bytes.fromhex("2200000081")),
            codec.enumeration(32, 9),
            codec.raw(33, bytes([255] * 6)),
        )
    )
    receive(None, bytearray(codec.frame(5, body)))
    assert state[FAULT_FLAGS["head_motor"]] is True
    assert state[FAULT_FLAGS["light"]] is True
    assert state[FAULT_FLAGS["foot_motor"]] is False
    assert state[IDENTITY] == "unset"
    assert state[PARTNER_CONNECTED] is True and state[PARTNER_BROADCAST] is True
    receive(
        None,
        bytearray(codec.frame(5, codec.raw(31, b"\x02").encode() + codec.raw(33, b"").encode())),
    )
    assert state[FAULT_FLAGS["head_motor"]] is False
    assert state[FAULT_FLAGS["foot_motor"]] is True
    assert state[PARTNER_CONNECTED] is False
    assert c.position_number_specs == ()


async def test_native_enum_and_fault_text_feedback():
    from custom_components.adjustable_bed.beds.ergobq.controller import FAULTS, IDENTITY, SIDE

    _, _, _, receive, state = await bed()
    entries = (codec.DP(9, codec.Kind.STRING, b"controlAb"),
               codec.DP(32, codec.Kind.STRING, b"1"),
               codec.DP(31, codec.Kind.STRING, b" 0X11 00-00 00 80 "))
    receive(None, bytearray(codec.frame(5, b"".join(dp.encode() for dp in entries))))
    assert (state[SIDE], state[IDENTITY], state[FAULTS]) == ("ab", "a", 0x80)


async def test_partial_massage_edits_preserve_sent_fields_and_newer_reports():
    c, _, client, receive, _ = await bed()
    initial = codec.Massage(True, 3, 0, 15)
    c._status({12: initial.encode(), 14: initial.encode(), 18: False})
    await c.change_massage("head", "intensity", 4)
    await c.change_massage("head", "mode", 1)
    latest = codec.parse_frame(bytes.fromhex(frames(client)[-1]))
    assert codec.parse_dps(latest.payload)[12] == codec.Massage(True, 4, 1, 15).encode()

    async def report_during_write(*_args, **_kwargs):
        receive(None, bytearray(codec.frame(5, codec.raw(12, initial.encode()).encode())))

    client.write_gatt_char.side_effect = report_during_write
    await c.change_massage("head", "intensity", 5)
    assert c._massages["head"] == initial
    client.write_gatt_char.side_effect = None
    await c.set_massage_sync(True)
    await c.change_massage("legs", "intensity", 4)
    assert list(codec.parse_dps(codec.parse_frame(bytes.fromhex(frames(client)[-1])).payload)) == [
        12,
        14,
    ]


def test_identity_is_exact_and_private_inputs_are_redacted():
    assert app.product(b"txbazdssmqcnndfc") == "txbazdssmqcnndfc"
    assert app.product(b"txbazdssmqcnndfc", "MindLax") is None
    assert app.product(b"buhvwxxrdccgzvcz") is None
    assert app.axes_for({}, current=False) == (1, 2)
    assert app.axes_for({app.SERIAL: "010203040405"}, current=False) == (1, 2, 3, 4)
    assert app.axes_for({"product_type": "unknown"}, current=True) == (1, 2, 3)
    assert app.validate_setup({"product_type": "unknown"}, current=True) == {
        "product_type": "ergobq_identity"
    }
    with pytest.raises(ValueError):
        app.axes_for({app.SERIAL: "01"}, current=False)
    assert redact_bundle({app.STAMP: "12", app.SERIAL: "010203040405"}) == {
        app.STAMP: REDACTED,
        app.SERIAL: REDACTED,
    }
