"""Session sequencing, transport identity, state and cancellation on mocked BLE."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.adjustable_bed.beds.sleeptracker import protocol as p
from custom_components.adjustable_bed.beds.sleeptracker.controller import SleeptrackerController
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from tests.state_helpers import state_writer


class Processor:
    def __init__(self, *, model="ergo_prosmart", restricted=False, mtu=23):
        self.receivers = {}
        self.outgoing = {uuid: p.Reassembler() for uuid in (p.AUTH_UUID, p.CONTROL_UUID)}
        self.requests = []
        self.frames = []
        self.hold = asyncio.Event()
        self.block_movement = False
        self.char = {
            uuid: SimpleNamespace(
                uuid=uuid,
                handle=index,
                properties=["read", "write", "notify", "write-without-response"],
                max_write_without_response_size=mtu - 3,
            )
            for index, uuid in enumerate(
                (p.HELLO_UUID, p.AUTH_UUID, p.CONTROL_UUID, p.FIRMWARE_UUID)
            )
        }
        self.client = SimpleNamespace(
            is_connected=True,
            mtu_size=mtu,
            services=SimpleNamespace(
                get_service=lambda uuid: (
                    SimpleNamespace(characteristics=list(self.char.values()))
                    if uuid == p.SERVICE_UUID
                    else None
                )
            ),
            read_gatt_char=AsyncMock(side_effect=self.read),
            write_gatt_char=AsyncMock(side_effect=self.write),
            start_notify=AsyncMock(side_effect=self.subscribe),
            stop_notify=AsyncMock(),
            disconnect=AsyncMock(side_effect=self.disconnect),
        )
        self.states = {}

        async def executor(fn, *args):
            return fn(*args)

        def create_task(coro, *, eager_start=True):
            return asyncio.Task(coro, eager_start=eager_start)

        self.coordinator = SimpleNamespace(
            client=self.client,
            address="AA:BB:CC:01:02:03",
            motor_count=3,
            motor_pulse_count=1,
            motor_pulse_delay_ms=10,
            cancel_command=asyncio.Event(),
            hass=SimpleNamespace(async_create_task=create_task, async_add_executor_job=executor),
            record_command_trace=MagicMock(),
            handle_controller_state_updates=state_writer(self.states),
        )
        self.bed = SleeptrackerController(
            self.coordinator,
            model=model,
            unit_number=0 if restricted else 2,
            snapshot_side=1,
            restricted=restricted,
        )

    def subscribe(self, char, callback):
        self.receivers[char.uuid] = callback

    async def read(self, char):
        if char.uuid == p.FIRMWARE_UUID:
            return b"1.5.4"
        if char.uuid == p.HELLO_UUID:
            value = {
                "authCode": "synthetic-secret",
                "macAddress": "AA:BB:CC:01:02:03",
                "Serial": "private",
                "FSPVersion": "6.1.56",
                "motorMeta": {"capabilities": [{"controllerModel": "BEST"}]},
                "leftSensor": {
                    "motors_bitfield": 7,
                    "massagers_bitfield": 3,
                    "sample_range": 42,
                    "status": "Connected",
                },
            }
            return p.frames(json.dumps(value).encode(), 500)[0]
        raise AssertionError("Unexpected continuation read")

    async def write(self, char, data, response):
        self.frames.append((char.uuid, bytes(data), response))
        if (payload := self.outgoing[char.uuid].feed(bytes(data))) is None:
            return
        value = json.loads(payload)
        self.requests.append((char.uuid, value))
        if self.block_movement and value.get("request", {}).get("movement", {}).get("action") in (
            "up",
            "down",
        ):
            self.hold.set()
            return
        reply = (
            {"details": {"token": "session-secret", "validUntil": 123}}
            if char.uuid == p.AUTH_UUID
            else {
                "details": {
                    "body": {
                        "snapshots": [
                            {
                                "massagePattern": 1,
                                "head": {"massage": {"strength": 4}},
                                "safetyLightOn": True,
                                "fan": {"leftLevel": 2, "leftIsHeating": True},
                            }
                        ],
                        "invariants": [{"type": "controller", "model": "BEST", "version": 80}],
                    }
                }
            }
        )
        for frame in p.frames(json.dumps(reply).encode(), 500):
            self.receivers[char.uuid](char, bytearray(frame))

    def disconnect(self):
        self.client.is_connected = False
        self.bed.on_disconnect()


def reply_with(target: Processor, value, channel=p.CONTROL_UUID) -> None:
    encoded = value if isinstance(value, bytes) else json.dumps(value).encode()

    async def write(char, data, response):
        if char.uuid != channel:
            return await target.write(char, data, response)
        target.frames.append((char.uuid, bytes(data), response))
        if (payload := target.outgoing[char.uuid].feed(bytes(data))) is not None:
            target.requests.append((char.uuid, json.loads(payload)))
            for frame in p.frames(encoded, 500):
                target.receivers[char.uuid](char, bytearray(frame))

    target.client.write_gatt_char.side_effect = write


@pytest.mark.parametrize("phase", ["hello", "auth", "status"])
async def test_empty_startup_reply_closes_session(phase) -> None:
    target = Processor()
    if phase == "hello":
        target.client.read_gatt_char.return_value = p.frames(b"{}", 500)[0]
        target.client.read_gatt_char.side_effect = None
    else:
        reply_with(target, {}, p.AUTH_UUID if phase == "auth" else p.CONTROL_UUID)
    with pytest.raises(ValueError, match="nonempty"):
        await target.bed.start_notify()
    assert not target.client.is_connected
    assert not target.bed.protocol_diagnostics["session_ready"]
    assert not target.bed.protocol_diagnostics["authenticated"]


@pytest.mark.parametrize("action", ["climate", "movement", "release"])
async def test_empty_control_reply_releases_without_acknowledged_state(action) -> None:
    target = Processor(model="activebreeze_large")
    await target.bed.start_notify()
    reply_with(target, {})
    with pytest.raises(ValueError, match="nonempty"):
        if action == "climate":
            await target.bed.async_execute_sleeptracker_request(
                p.Request("climate", fan_side="left", heating=True, level=3, constant=False)
            )
        elif action == "movement":
            await target.bed.move_back_up()
        else:
            await target.bed._release()
    assert not target.client.is_connected
    assert not target.bed.protocol_diagnostics["session_ready"]
    assert target.states.get("sleeptracker_left_commanded_timer_seconds") is None
    assert target.states.get("sleeptracker_left_curve") is None
    final = target.requests[-1][1]["request"]
    assert "stop" in final or final.get("movement", {}).get("action") == "stop"


@pytest.mark.parametrize("reply", [{"details": {}}, {"body": {"snapshots": []}}])
async def test_nonempty_partial_reply_remains_valid(reply) -> None:
    target = Processor(model="activebreeze_large")
    await target.bed.start_notify()
    reply_with(target, reply)
    await target.bed.async_execute_sleeptracker_request(
        p.Request("climate", fan_side="left", heating=True, level=3)
    )
    assert target.states["sleeptracker_left_commanded_timer_seconds"] == 3600
    assert target.states["sleeptracker_left_level"] == 2
    assert target.bed.protocol_diagnostics["session_ready"]
    await target.bed.stop_notify()


async def test_consecutive_fragmented_replies_with_eager_ha_task_creation() -> None:
    target = Processor()
    await target.bed.start_notify()
    remaining = []

    async def read(char):
        assert char.uuid == p.CONTROL_UUID
        return remaining.pop(0)

    async def write(char, data, response):
        if target.outgoing[char.uuid].feed(bytes(data)) is not None:
            parts = p.frames(b'{"details":{"body":{"snapshots":[]}}}', 15)
            remaining.extend(parts[1:])
            target.receivers[char.uuid](char, bytearray(parts[0]))

    target.client.read_gatt_char.side_effect = read
    target.client.write_gatt_char.side_effect = write
    for _ in range(2):
        await target.bed.read_positions()
        assert not remaining
        assert not target.bed._reads
    await target.bed.stop_notify()


async def test_cancelled_old_continuation_cannot_remove_new_generation_task() -> None:
    target = Processor()
    await target.bed.start_notify()
    entered = asyncio.Event()

    async def read(char):
        entered.set()
        await asyncio.Event().wait()

    target.client.read_gatt_char.side_effect = read
    future = asyncio.get_running_loop().create_future()
    target.bed._pending[p.CONTROL_UUID] = future
    target.bed._accept(p.CONTROL_UUID, p.frames(b'{"details":{}}', 5)[0])
    await entered.wait()
    old = target.bed._reads[p.CONTROL_UUID]
    target.bed.on_disconnect()
    replacement = asyncio.create_task(asyncio.Event().wait())
    target.bed._reads[p.CONTROL_UUID] = replacement
    await old
    assert target.bed._reads[p.CONTROL_UUID] is replacement
    assert isinstance(future.exception(), ConnectionError)
    target.bed._pending.clear()
    target.bed.on_disconnect()
    with pytest.raises(asyncio.CancelledError):
        await replacement
    assert not target.bed._reads and not target.bed._buffers


@pytest.mark.parametrize("axis", ["head", "foot", "lumbar"])
@pytest.mark.parametrize("source", ["write", "reply"])
async def test_early_transport_timeout_reaches_caller_after_axis_release(axis, source) -> None:
    target = Processor()
    await target.bed.start_notify()
    target.coordinator.motor_pulse_delay_ms = 1000
    if source == "write":
        original = target.client.write_gatt_char.side_effect

        async def fail_once(char, data, response):
            target.client.write_gatt_char.side_effect = original
            raise TimeoutError("ATT failed")

        target.client.write_gatt_char.side_effect = fail_once
    else:
        target.block_movement = True
    with (
        patch("custom_components.adjustable_bed.beds.sleeptracker.controller.REPLY_TIMEOUT", 0.001),
        pytest.raises(TimeoutError),
    ):
        await target.bed._move(axis, "up")
    assert target.requests[-1][1]["request"]["movement"] == {
        "position": {"side": 2, "location": axis},
        "action": "stop",
    }
    assert not target.client.is_connected


async def test_local_hold_expiry_is_successful_and_releases() -> None:
    target = Processor()
    await target.bed.start_notify()
    target.block_movement = True
    target.coordinator.motor_pulse_delay_ms = 1
    await target.bed.move_back_up()
    assert target.requests[-1][1]["request"]["movement"]["action"] == "stop"
    assert not target.client.is_connected


@pytest.mark.parametrize("ordinal", range(4))
@pytest.mark.parametrize("mode", [0, 2])
@pytest.mark.parametrize("count", [2, 3])
@pytest.mark.parametrize("scalar", [7, "not-a-remote-snapshot", True])
async def test_wind_down_transaction_ignores_unconsumed_later_scalar(
    ordinal, mode, count, scalar
) -> None:
    target = Processor()
    await target.bed.start_notify()
    target.bed._snapshot_side = ordinal
    target.bed._state["wind_down_running"] = mode == 0
    snapshots = [{"side": (ordinal + 1) % 4, "windDownMode": mode}, scalar]
    if count == 3:
        snapshots.append({"windDownMode": 0 if mode else 2})
    reply_with(target, {"details": {"body": {"snapshots": snapshots}}})
    prior_remote = {
        key: target.states[key]
        for key in (
            "sleeptracker_massage_pattern",
            "sleeptracker_light_on",
            "sleeptracker_massage_head_strength",
            "sleeptracker_left_level",
        )
    }
    await target.bed.read_positions()
    assert target.states["sleeptracker_wind_down_running"] is (mode != 0)
    assert all(target.states[key] == value for key, value in prior_remote.items())
    assert target.client.is_connected and target.bed.protocol_diagnostics["session_ready"]
    target.client.write_gatt_char.side_effect = target.write
    await target.bed.read_positions()
    assert target.bed.protocol_diagnostics["session_ready"]
    await target.bed.stop_notify()


@pytest.mark.parametrize(
    "snapshots",
    [
        [7, {"windDownMode": 2}],
        [{"windDownMode": 2}, []],
        [{"windDownMode": 2, "head": 7}],
        [{"windDownMode": 2, "fan": 7}],
    ],
)
async def test_wind_down_transaction_rejects_malformed_consumed_shapes(snapshots) -> None:
    target = Processor()
    await target.bed.start_notify()
    reply_with(target, {"details": {"body": {"snapshots": snapshots}}})
    with pytest.raises(ValueError):
        await target.bed.read_positions()
    assert not target.client.is_connected
    assert target.states["sleeptracker_wind_down_running"] is False


@pytest.mark.parametrize(
    "model,operation",
    [
        (model, operation)
        for model in ("ergo_prosmart", "activebreeze_large", "activebreeze_small", "slim_prosmart")
        for operation in ("read", "wind_down", "climate")
        if operation != "climate" or p.MODELS[model].breeze
    ],
)
@pytest.mark.parametrize(
    "snapshots",
    [
        [{"windDownMode": 2, "unused": [[]]}, 7],
        [{"windDownMode": 2}, 7, {"unused": [[]]}],
    ],
)
async def test_nested_array_reply_cannot_publish_acknowledged_state(model, operation, snapshots) -> None:
    target = Processor(model=model)
    await target.bed.start_notify()
    reply_with(target, {"details": {"body": {"snapshots": snapshots}}})
    with pytest.raises(ValueError, match="nested array"):
        if operation == "read":
            await target.bed.read_positions()
        elif operation == "wind_down":
            await target.bed.async_execute_sleeptracker_request(p.Request("wind_down", mode=1))
        else:
            await target.bed.async_execute_sleeptracker_request(
                p.Request("climate", fan_side="left", heating=True, level=3)
            )
    assert not target.client.is_connected
    assert not target.bed.protocol_diagnostics["session_ready"]
    assert target.states["sleeptracker_wind_down_running"] is False
    assert target.states.get("sleeptracker_left_commanded_timer_seconds") is None


@pytest.mark.parametrize(
    "model,operation",
    [
        (model, operation)
        for model in ("ergo_prosmart", "activebreeze_large", "activebreeze_small", "slim_prosmart")
        for operation in ("read", "wind_down", "climate")
        if operation != "climate" or p.MODELS[model].breeze
    ],
)
@pytest.mark.parametrize(
    "raw",
    [
        b'{"details":{"body":{"snapshots":[{"windDownMode":2,"unused":[[]],"unused":0},7]}}}',
        b'{"details":{"body":{"snapshots":[{"windDownMode":2,"unused":[[]],"unused":{}},7]}}}',
        b'{"details":{"body":{"unused":[[]]},"body":{"snapshots":[{"windDownMode":2},7]}}}',
        b'{"details":{"unused":[[]]},"details":{"body":{"snapshots":[{"windDownMode":2},7]}}}',
        b'{"details":{"body":{"snapshots":[{"windDownMode":2,"unused":{"deep":[[]]},"unused":0},7]}}}',
    ],
)
async def test_duplicate_key_reply_cannot_publish_acknowledged_state(model, operation, raw) -> None:
    target = Processor(model=model)
    await target.bed.start_notify()
    reply_with(target, raw)
    with pytest.raises(ValueError, match="nested array"):
        if operation == "read":
            await target.bed.read_positions()
        elif operation == "wind_down":
            await target.bed.async_execute_sleeptracker_request(p.Request("wind_down", mode=1))
        else:
            await target.bed.async_execute_sleeptracker_request(
                p.Request("climate", fan_side="left", heating=True, level=3)
            )
    assert not target.client.is_connected
    assert target.states["sleeptracker_wind_down_running"] is False
    assert target.states.get("sleeptracker_left_commanded_timer_seconds") is None


async def test_nonpremium_remote_rejects_scalar_snapshots() -> None:
    target = Processor(model="ergo")
    await target.bed.start_notify()
    reply_with(target, {"details": {"body": {"snapshots": [{"windDownMode": 2}, 7]}}})
    with pytest.raises(ValueError):
        await target.bed.read_positions()
    assert not target.client.is_connected


async def test_authenticated_handshake_and_transport_bounded_frames() -> None:
    target = Processor(mtu=23)
    await target.bed.start_notify()
    assert [uuid for uuid, _ in target.requests] == [p.AUTH_UUID, p.CONTROL_UUID]
    assert target.requests[0][1]["type"] == "authenticate"
    assert target.requests[1][1] == {"wsCommand": "motor-status", "authToken": "session-secret"}
    assert all(len(frame) <= 20 for _, frame, _ in target.frames)
    assert [call.args[0].uuid for call in target.client.start_notify.await_args_list] == [
        p.HELLO_UUID,
        p.AUTH_UUID,
        p.CONTROL_UUID,
    ]
    diagnostics = json.dumps(target.bed.protocol_diagnostics)
    assert (
        "synthetic-secret" not in diagnostics
        and "session-secret" not in diagnostics
        and "private" not in diagnostics
    )
    assert target.states["sleeptracker_massage_head_strength"] == 4
    assert target.states["sleeptracker_left_mode"] == "heat"
    assert target.bed.protocol_diagnostics["layout_matches_report"] is True
    assert target.bed.protocol_diagnostics["reported_controller_version"] == 80
    assert not target.bed.supports_position_feedback
    assert target.bed.position_number_specs == ()
    assert not target.bed.supports_single_address_pairing
    for call in target.coordinator.record_command_trace.call_args_list:
        assert call.kwargs["payload"]["hex"] == "**REDACTED**"
    await target.bed.stop_notify()


def with_hello(target: Processor, **fields) -> None:
    async def read(char):
        if char.uuid != p.HELLO_UUID:
            return await target.read(char)
        hello = json.loads(p.Reassembler().feed(await target.read(char)))
        hello.update(fields)
        for key in [key for key, value in fields.items() if value is None]:
            del hello[key]
        return p.frames(json.dumps(hello).encode(), 500)[0]

    target.client.read_gatt_char.side_effect = read


@pytest.mark.parametrize(
    "mac,identifier,source",
    [
        ("54-ef-fe-25-00-e3", "54-ef-fe-25-00-e3", "hello"),
        (None, "AA:BB:CC:01:02:03", "configured_address"),
    ],
)
async def test_login_hashes_the_processor_hello_mac_text(mac, identifier, source) -> None:
    target = Processor()
    with_hello(target, macAddress=mac)
    with patch.object(p, "authentication", wraps=p.authentication) as authentication:
        await target.bed.start_notify()
    assert authentication.call_args.args == (identifier, "synthetic-secret")
    assert target.bed.protocol_diagnostics["auth_identifier_source"] == source
    await target.bed.stop_notify()


async def test_rejected_login_continues_tokenless_and_reports_the_refusal() -> None:
    target = Processor()

    async def write(char, data, response):
        target.frames.append((char.uuid, bytes(data), response))
        if (payload := target.outgoing[char.uuid].feed(bytes(data))) is None:
            return
        target.requests.append((char.uuid, json.loads(payload)))
        reply = b'{"details":"login failed"}' if char.uuid == p.AUTH_UUID else b'{"details":"denied"}'
        for frame in p.frames(reply, 500):
            target.receivers[char.uuid](char, bytearray(frame))

    target.client.write_gatt_char.side_effect = write
    with pytest.raises(
        ValueError, match="after authentication returned no session token: denied"
    ):
        await target.bed.start_notify()
    # As in the app, a refused login still sends status, without a token.
    assert target.requests[1] == (p.CONTROL_UUID, {"wsCommand": "motor-status"})
    assert not target.client.is_connected


async def test_restricted_status_refusal_names_the_processor_reply() -> None:
    target = Processor(restricted=True)
    reply_with(target, {"details": "not allowed"})
    with pytest.raises(ValueError, match=r"rejected the request: not allowed$"):
        await target.bed.start_notify()


async def test_restricted_session_and_explicit_light_route() -> None:
    target = Processor(restricted=True)
    await target.bed.start_notify()
    assert [uuid for uuid, _ in target.requests] == [p.CONTROL_UUID]
    await target.bed.lights_toggle()
    assert target.requests[-1][1] == {"command": "light", "params": {"operation": "toggle"}}
    await target.bed.stop_notify()


async def test_restricted_route_does_not_require_unused_auth_or_firmware_read() -> None:
    target = Processor(restricted=True)
    del target.char[p.AUTH_UUID]

    async def read(char):
        if char.uuid == p.FIRMWARE_UUID:
            raise OSError("Optional revision read unavailable")
        return await target.read(char)

    target.client.read_gatt_char.side_effect = read
    await target.bed.start_notify()
    assert [call.args[0].uuid for call in target.client.start_notify.await_args_list] == [
        p.HELLO_UUID,
        p.CONTROL_UUID,
    ]
    assert target.bed.protocol_diagnostics["session_ready"] is True
    await target.bed.stop_notify()


@pytest.mark.parametrize("task_cancel", [False, True])
async def test_movement_release_ignores_cancel_and_discards_late_session(task_cancel) -> None:
    target = Processor()
    await target.bed.start_notify()
    target.block_movement = True
    task = asyncio.create_task(target.bed.move_back_up())
    await target.hold.wait()
    if task_cancel:
        task.cancel()
    else:
        target.coordinator.cancel_command.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert target.requests[-1][1]["request"]["movement"] == {
        "position": {"side": 2, "location": "head"},
        "action": "stop",
    }
    assert target.client.disconnect.await_count == 1
    assert target.bed.protocol_diagnostics["authenticated"] is False
    assert target.bed.protocol_diagnostics["session_ready"] is False


async def test_completed_movement_has_axis_release_and_no_fixed_refresh_delay() -> None:
    target = Processor()
    await target.bed.start_notify()
    await target.bed.move_lumbar_up()
    movements = [
        value["request"]["movement"]
        for _, value in target.requests
        if "movement" in value.get("request", {})
    ]
    assert movements[0] == {
        "position": {"side": 2, "location": "lumbar"},
        "action": "up",
        "ticks": 4,
        "waitForResponse": False,
    }
    assert movements[-1]["action"] == "stop"
    await target.bed.stop_notify()


async def test_hold_ending_mid_reply_keeps_session_and_reported_state() -> None:
    """Issue #693: each lumbar hold ended by disconnecting, and its snapshot-less
    replies showed pattern 0 and unknown massage selects."""
    target = Processor()
    await target.bed.start_notify()
    reported = dict(target.states)
    assert reported["sleeptracker_massage_pattern_option"] == "one"
    encoded = json.dumps({"details": {"body": {}}}).encode()
    loop = asyncio.get_running_loop()

    async def slow_reply(char, data, response):
        target.frames.append((char.uuid, bytes(data), response))
        if (payload := target.outgoing[char.uuid].feed(bytes(data))) is None:
            return
        target.requests.append((char.uuid, json.loads(payload)))
        for frame in p.frames(encoded, 500):
            loop.call_later(0.004, target.receivers[char.uuid], char, bytearray(frame))

    target.client.write_gatt_char.side_effect = slow_reply
    await target.bed.move_lumbar_up()
    movements = [
        value["request"]["movement"]["action"]
        for _, value in target.requests
        if "movement" in value.get("request", {})
    ]
    assert movements[0] == "up" and movements[-1] == "stop"
    assert "stop" not in movements[:-1]
    target.client.disconnect.assert_not_awaited()
    assert target.bed.protocol_diagnostics["session_ready"] is True
    for key in (
        "sleeptracker_massage_pattern",
        "sleeptracker_massage_pattern_option",
        "sleeptracker_massage_head_level",
        "sleeptracker_massage_foot_level",
        "sleeptracker_light_on",
    ):
        assert target.states[key] == reported[key]
    await target.bed.stop_notify()


@pytest.mark.parametrize(("heating", "level"), [(True, 3), (True, 0), (False, 0)])
async def test_heat_and_off_never_send_constant(heating: bool, level: int) -> None:
    """Constant is a cooling choice: the app's heat and off actions send false."""
    target = Processor(model="activebreeze_small")
    await target.bed.start_notify()
    await target.bed.async_execute_sleeptracker_request(
        p.Request("climate", fan_side="left", level=level, heating=heating, constant=True)
    )
    fan = target.requests[-1][1]["request"]["fanControl"]
    assert fan["leftIsConstant"] is False
    assert target.states["sleeptracker_left_curve"] == "curve"
    await target.bed.stop_notify()


async def test_service_and_entity_climate_model_gates() -> None:
    target = Processor(model="activebreeze_small")
    await target.bed.start_notify()
    await target.bed.async_execute_sleeptracker_request(
        p.Request("climate", fan_side="left", level=3, heating=False, constant=False)
    )
    fan = target.requests[-1][1]["request"]["fanControl"]
    assert fan == {
        "position": {"side": 0},
        "leftIsConstant": False,
        "leftIsHeating": False,
        "leftLevel": 3,
        "leftTimer": 36000,
    }
    assert target.states["sleeptracker_left_curve"] == "curve"
    assert target.states["sleeptracker_left_commanded_timer_seconds"] == 36000
    spec = next(
        s for s in target.bed.controller_number_specs if s.key == "sleeptracker_right_level"
    )
    await spec.set_fn(target.bed, 1)
    assert "rightLevel" in target.requests[-1][1]["request"]["fanControl"]
    await target.bed.stop_notify()
    generic = Processor(model="ergo")
    with pytest.raises(ValueError):
        generic.bed.validate_sleeptracker_request(p.Request("climate"))
    assert not any("level" in s.key for s in generic.bed.controller_number_specs)
    assert generic.bed.memory_slot_count == 1
    assert not generic.bed.supports_preset_tv


async def test_wrong_service_cannot_send_json_to_uart() -> None:
    target = Processor()
    target.client.services.get_service = lambda uuid: None
    with pytest.raises(ConnectionError, match="processor service"):
        await target.bed.start_notify()
    assert not target.client.write_gatt_char.called


async def test_first_service_precedence_is_not_fallback_after_missing_channels() -> None:
    target = Processor()
    target.client.services.get_service = lambda uuid: SimpleNamespace(
        characteristics=[] if uuid == p.SERVICE_UUID else list(target.char.values())
    )
    with pytest.raises(ConnectionError, match="lacks"):
        await target.bed.start_notify()
    assert not target.client.write_gatt_char.called


async def test_read_continuation_uses_same_channel() -> None:
    target = Processor(restricted=True)
    parts = list(p.frames(b'{"FSPVersion":"6.1.56"}', 10))

    async def read(char):
        if char.uuid == p.HELLO_UUID:
            return parts.pop(0)
        return b"1.0"

    target.client.read_gatt_char.side_effect = read
    await target.bed.start_notify()
    assert not parts
    assert [call.args[0].uuid for call in target.client.read_gatt_char.await_args_list].count(
        p.HELLO_UUID
    ) == 3
    await target.bed.stop_notify()


async def test_bluez_read_echo_is_not_fed_twice() -> None:
    """BlueZ reports a read's value as a notification too; feed it once."""
    target = Processor(restricted=True)
    parts = list(p.frames(b'{"FSPVersion":"6.1.56"}', 10))

    async def read(char):
        if char.uuid == p.HELLO_UUID:
            frame = parts.pop(0)
            if (receive := target.receivers.get(char.uuid)) is not None:
                receive(char, bytearray(frame))
            return frame
        return b"1.0"

    target.client.read_gatt_char.side_effect = read
    await target.bed.start_notify()
    assert not parts
    await target.bed.stop_notify()


async def test_bluez_echo_completes_a_command_reply_before_its_read_returns() -> None:
    """The late read result must not reach the next command's reply."""
    target = Processor(model="activebreeze_small")
    await target.bed.start_notify()
    receive = target.receivers[p.CONTROL_UUID]
    parts: list[bytes] = []

    def split_reply(char, data):
        first, *rest = p.frames(bytes(data[2:]), 40)
        parts.extend(rest)
        receive(char, bytearray(first))

    async def read(char):
        frame = parts.pop(0)
        receive(char, bytearray(frame))
        for _ in range(5):
            await asyncio.sleep(0)
        return frame

    target.receivers[p.CONTROL_UUID] = split_reply
    target.client.read_gatt_char.side_effect = read
    for level in (1, 3):
        await target.bed.async_execute_sleeptracker_request(
            p.Request("climate", fan_side="left", level=level, heating=False, constant=False)
        )
        assert not parts
    target.client.disconnect.assert_not_awaited()
    assert target.bed.protocol_diagnostics["session_ready"] is True
    await target.bed.stop_notify()


async def test_old_callbacks_are_ignored_after_disconnect() -> None:
    target = Processor()
    await target.bed.start_notify()
    old = target.receivers[p.CONTROL_UUID]
    target.bed.on_disconnect()
    before = dict(target.states)
    old(
        target.char[p.CONTROL_UUID],
        bytearray(p.frames(b'{"body":{"snapshots":[{"massagePattern":3}]}}', 500)[0]),
    )
    assert target.states == before


def test_saving_disabled_only_for_exact_processor_type() -> None:
    target = Processor()
    for processor_type in (5, 6, 7):
        target.bed._processor_type = processor_type
        with pytest.raises(ValueError):
            target.bed.validate_sleeptracker_request(
                p.Request("preset", preset="zero_g", save=True)
            )
    for processor_type in (0, 4, 8, -1):
        target.bed._processor_type = processor_type
        target.bed.validate_sleeptracker_request(p.Request("preset", preset="zero_g", save=True))


@pytest.mark.parametrize("mode", [1, 2])
async def test_wind_down_mode_does_not_invent_a_countdown_parameter(mode) -> None:
    target = Processor()
    await target.bed.start_notify()
    await target.bed.async_execute_sleeptracker_request(p.Request("wind_down", mode=mode))
    assert target.requests[-1][1] == {
        "wsCommand": "motor-command",
        "authToken": "session-secret",
        "request": {"windDown": {"position": {"side": 2}, "mode": mode}},
    }
    await target.bed.massage_off()
    assert target.requests[-1][1]["request"]["stop"] == {
        "action": "massage",
        "position": {"side": 2},
    }
    await target.bed.stop_notify()


async def test_missing_movement_reply_still_releases_within_hold_budget() -> None:
    target = Processor()
    await target.bed.start_notify()
    target.block_movement = True
    await asyncio.wait_for(target.bed.move_back_down(), timeout=0.5)
    assert target.requests[-1][1]["request"]["movement"]["action"] == "stop"
    assert not target.client.is_connected


async def test_explicit_write_cancel_releases_all_and_reauthenticates() -> None:
    target = Processor()
    await target.bed.start_notify()
    target.block_movement = True
    cancel = asyncio.Event()
    task = asyncio.create_task(
        target.bed.write_command(p.movement("head", "up", 2, "session-secret"), cancel_event=cancel)
    )
    await target.hold.wait()
    cancel.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert target.requests[-1][1]["request"]["stop"]["action"] == "all"
    # The cancelled session keeps its last reported state; nothing is invented.
    assert target.states["sleeptracker_massage_head_strength"] == 4
    assert target.states["sleeptracker_left_mode"] == "heat"
    target.client.is_connected = True
    await target.bed.start_notify()
    assert sum(uuid == p.AUTH_UUID for uuid, _ in target.requests) == 2
    assert target.bed.protocol_diagnostics["session_ready"] is True
    await target.bed.stop_notify()


async def test_identify_cancellation_sends_literal_light_off() -> None:
    target = Processor()
    await target.bed.start_notify()
    task = asyncio.create_task(target.bed.async_execute_sleeptracker_request(p.Request("identify")))
    while not any(value.get("command") == "light" for _, value in target.requests):
        await asyncio.sleep(0)
    target.coordinator.cancel_command.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert target.requests[-1][1] == {"side": 1, "command": "light", "params": {"operation": "off"}}
    await target.bed.stop_notify()


async def test_local_identification_uses_four_response_driven_bare_lights_and_cleanup() -> None:
    target = Processor(restricted=True)
    await target.bed.start_notify()
    await target.bed.async_execute_sleeptracker_request(p.Request("identify", mode=2))
    lights = [value for _, value in target.requests if value.get("command") == "light"]
    assert [value["params"]["operation"] for value in lights] == [
        "toggle",
        "off",
        "toggle",
        "off",
        "off",
    ]
    assert all(set(value) == {"command", "params"} for value in lights)
    await target.bed.stop_notify()


@pytest.mark.parametrize("mode,restricted", [(1, False), (2, True)])
@pytest.mark.parametrize(
    "raw,invalid",
    [
        (b'{}', True),
        (b'{"unused":[[]]}', True),
        (b'{"unused":[[]],"unused":0}', True),
        (b'{"details":{"body":{}}}', False),
        (b'{"unused":[{"children":[true,null,7]}]}', False),
    ],
)
async def test_identification_final_off_validates_reply_before_session_reuse(mode, restricted, raw, invalid) -> None:
    target = Processor(restricted=restricted)
    await target.bed.start_notify()
    count = 0

    async def write(char, data, response):
        nonlocal count
        target.frames.append((char.uuid, bytes(data), response))
        if (payload := target.outgoing[char.uuid].feed(bytes(data))) is None:
            return
        target.requests.append((char.uuid, json.loads(payload)))
        count += 1
        reply = raw if count == 5 else b'{"details":{"body":{"snapshots":[{"windDownMode":0}]}}}'
        for frame in p.frames(reply, 500):
            target.receivers[char.uuid](char, bytearray(frame))

    async def immediate(coro, *, timeout):
        coro.close()
        raise TimeoutError

    target.client.write_gatt_char.side_effect = write
    with patch("custom_components.adjustable_bed.beds.sleeptracker.controller.asyncio.wait_for", immediate):
        if invalid:
            with pytest.raises(ValueError):
                await target.bed.async_execute_sleeptracker_request(p.Request("identify", mode=mode))
        else:
            await target.bed.async_execute_sleeptracker_request(p.Request("identify", mode=mode))
    assert count == 5
    assert target.requests[-1][1]["params"]["operation"] == "off"
    assert target.client.is_connected is (not invalid)
    assert target.bed.protocol_diagnostics["session_ready"] is (not invalid)
    if invalid:
        assert target.bed._token is None
        assert target.states["sleeptracker_wind_down_running"] is False
        with pytest.raises(ConnectionError):
            await target.bed.lights_toggle()
    else:
        target.client.write_gatt_char.side_effect = target.write
        await target.bed.read_positions()
        assert target.bed.protocol_diagnostics["session_ready"]
        await target.bed.stop_notify()


def test_metadata_preserves_optional_sensor_count_rule_and_firmware_ui_gates() -> None:
    target = Processor(model="activebreeze_small")
    target.bed._parse_hello(
        {
            "product": "sleeptracker",
            "FSPVersion": "6.1.55",
            "leftSensor": {"status": "Disconnected", "motors_bitfield": 128},
            "rightSensor": {"status": "Connected", "massagers_bitfield": 255},
            "motorMeta": {"capabilities": [{"controllerModel": "SLIM_BEST"}]},
        }
    )
    target.bed._update_status(
        {
            "body": {
                "invariants": [
                    {"type": "controller", "model": "ACTIVE_BREEZE_SMALL", "version": 112}
                ]
            }
        }
    )
    metadata = target.bed.protocol_diagnostics
    assert metadata["connected_sensor_count"] == 1
    assert metadata["setup_connected_sensor_count"] == 0
    assert metadata["left_sensor_motors_bitfield"] == 128
    assert metadata["hello_layout_alias"] == 19
    assert metadata["layout_id"] == 21
    assert metadata["app_firmware_threshold"] == 113
    assert metadata["app_firmware_below_threshold"] is True


async def test_late_read_cannot_restore_disconnected_state() -> None:
    target = Processor()
    await target.bed.start_notify()
    entered, finish = asyncio.Event(), asyncio.Event()

    async def read(char):
        entered.set()
        await finish.wait()
        return p.frames(b'{"body":{"snapshots":[{"massagePattern":3}]}}', 500)[0]

    target.client.read_gatt_char.side_effect = read
    task = asyncio.create_task(target.bed._read(p.CONTROL_UUID))
    await entered.wait()
    target.bed.on_disconnect()
    before = dict(target.states)
    finish.set()
    await task
    assert target.states == before


async def test_reply_timeout_releases_and_closes_ambiguous_session() -> None:
    target = Processor()
    await target.bed.start_notify()
    target.block_movement = True
    with (
        patch("custom_components.adjustable_bed.beds.sleeptracker.controller.REPLY_TIMEOUT", 0.005),
        pytest.raises(TimeoutError),
    ):
        await target.bed.write_command(p.movement("head", "up", 2, "session-secret"))
    assert target.requests[-1][1]["request"]["stop"]["action"] == "all"
    assert not target.client.is_connected


@pytest.mark.parametrize(
    "key,value", [("sleeptracker_wave_minutes", 6), ("sleeptracker_left_level", 1.5)]
)
async def test_number_callbacks_reject_fractional_or_unsupported_values(key, value) -> None:
    target = Processor(model="activebreeze_large")
    spec = next(s for s in target.bed.controller_number_specs if s.key == key)
    with pytest.raises(ValueError):
        await spec.set_fn(target.bed, value)
    assert not target.client.write_gatt_char.called


def stepping_processor(target: Processor, *, head: int = 4, pattern: int = 1, moves: bool = True):
    """Reply to each massage step with the next app-expected state (0/4/6/8, 0-3)."""
    state = {"head": head, "pattern": pattern}
    original = target.client.write_gatt_char.side_effect

    async def write(char, data, response):
        if char.uuid != p.CONTROL_UUID:
            return await original(char, data, response)
        target.frames.append((char.uuid, bytes(data), response))
        if (payload := target.outgoing[char.uuid].feed(bytes(data))) is None:
            return
        value = json.loads(payload)
        target.requests.append((char.uuid, value))
        massage = value.get("request", {}).get("massage", {})
        if moves and massage.get("action") == "step":
            state["head"] = {0: 4, 4: 6, 6: 8, 8: 0}[state["head"]]
        elif moves and massage.get("action") == "pattern":
            state["pattern"] = (state["pattern"] + 1) % 4
        snapshot = {"massagePattern": state["pattern"], "head": {"massage": {"strength": state["head"]}}}
        reply = {"details": {"body": {"snapshots": [snapshot]}}}
        for frame in p.frames(json.dumps(reply).encode(), 500):
            target.receivers[char.uuid](char, bytearray(frame))

    target.client.write_gatt_char.side_effect = write


def massage_select(target: Processor, key: str):
    return next(s for s in target.bed.controller_select_specs if s.key == key)


@pytest.mark.parametrize(
    ("key", "option", "steps"),
    [
        ("sleeptracker_massage_head_level", "3", 2),
        ("sleeptracker_massage_head_level", "off", 3),
        ("sleeptracker_massage_head_level", "1", 0),
        ("sleeptracker_massage_pattern_option", "three", 2),
    ],
)
async def test_massage_select_steps_until_the_processor_reports_the_choice(key, option, steps) -> None:
    target = Processor()
    await target.bed.start_notify()
    stepping_processor(target)
    await massage_select(target, key).select_fn(target.bed, option)
    sent = [v["request"]["massage"] for _, v in target.requests if "massage" in v.get("request", {})]
    assert len(sent) == steps
    assert target.states[key] == option


@pytest.mark.parametrize("pattern", [0, 4])
async def test_pattern_off_sends_selected_unit_massage_stop(pattern) -> None:
    target = Processor(model="activebreeze_large")
    await target.bed.start_notify()
    reply_with(
        target,
        {"details": {"body": {"snapshots": [{"massagePattern": pattern}]}}},
    )
    target.requests.clear()

    await massage_select(target, "sleeptracker_massage_pattern_option").select_fn(target.bed, "off")

    assert target.requests == [
        (
            p.CONTROL_UUID,
            {
                "wsCommand": "motor-command",
                "authToken": "session-secret",
                "request": {"stop": {"action": "massage", "position": {"side": 2}}},
            },
        )
    ]
    assert target.states["sleeptracker_massage_pattern_option"] == "off"
    assert target.states["sleeptracker_massage_head_level"] == "off"
    assert target.states["sleeptracker_massage_foot_level"] == "off"


async def test_pattern_off_needs_no_prior_state_and_does_not_assume_a_stop() -> None:
    target = Processor()
    reply_with(target, {"details": {"body": {"snapshots": []}}})
    await target.bed.start_notify()
    assert "sleeptracker_massage_pattern_option" not in target.states
    target.client.write_gatt_char.side_effect = target.write
    target.requests.clear()

    # The default mock still reports One. Sending stop is not proof of stopping.
    await massage_select(target, "sleeptracker_massage_pattern_option").select_fn(target.bed, "off")

    assert len(target.requests) == 1
    assert target.requests[0][1]["request"] == {
        "stop": {"action": "massage", "position": {"side": 2}}
    }
    assert target.states["sleeptracker_massage_pattern_option"] == "one"


async def test_pattern_select_steps_from_an_idle_unlisted_pattern() -> None:
    """Split processors report 4 while idle; the app draws that as off (#693)."""
    target = Processor()
    await target.bed.start_notify()
    stepping_processor(target, pattern=4)
    await target.bed.read_positions()
    assert target.states["sleeptracker_massage_pattern_option"] == "off"
    target.requests.clear()
    select = massage_select(target, "sleeptracker_massage_pattern_option")
    await select.select_fn(target.bed, "two")
    assert sum("massage" in v.get("request", {}) for _, v in target.requests) == 2
    assert target.states["sleeptracker_massage_pattern_option"] == "two"


async def test_massage_select_refuses_without_a_reported_value() -> None:
    target = Processor()
    # A split reply carries no strength, so this session never saw one.
    reply_with(target, {"details": {"body": {"snapshots": [{"side": 0}, {"side": 1}]}}})
    await target.bed.start_notify()
    target.requests.clear()
    with pytest.raises(ValueError, match="has not reported"):
        await massage_select(target, "sleeptracker_massage_head_level").select_fn(target.bed, "2")
    assert target.requests == []


async def test_massage_select_stops_when_the_processor_does_not_advance() -> None:
    target = Processor()
    await target.bed.start_notify()
    stepping_processor(target, moves=False)
    with pytest.raises(ValueError, match="did not report"):
        await massage_select(target, "sleeptracker_massage_pattern_option").select_fn(
            target.bed, "three"
        )
    assert sum("massage" in v.get("request", {}) for _, v in target.requests) == 3


async def test_reported_state_survives_disconnect_and_a_fresh_controller() -> None:
    target = Processor(model="activebreeze_large")
    await target.bed.start_notify()
    await target.bed.stop_notify()
    published = dict(target.states)
    assert published["sleeptracker_layout"] == "ActiveBreeze large"
    assert published["sleeptracker_left_mode"] == "heat"
    assert published["sleeptracker_massage_head_level"] == "1"
    # The coordinator builds a new controller per connection; one whose reply
    # lacks the climate fields must not erase the previous session's values.
    fresh = SleeptrackerController(target.coordinator, model="activebreeze_large", unit_number=2)
    fresh._update_status({"details": {"body": {"snapshots": [{"massagePattern": 2}]}}})
    assert target.states["sleeptracker_left_mode"] == "heat"
    assert target.states["sleeptracker_massage_pattern_option"] == "two"


@pytest.mark.parametrize(
    "model", ["ergo_prosmart", "activebreeze_large", "activebreeze_small", "slim_prosmart"]
)
async def test_sound_massage_switch_sends_speaker_sync_and_shows_the_report(model) -> None:
    target = Processor(model=model)
    await target.bed.start_notify()
    spec = next(s for s in target.bed.controller_switch_specs if s.key == "sleeptracker_sound_massage")
    reply_with(target, {"details": {"body": {"snapshots": [{"speakerSync": True}]}}})
    await spec.set_fn(target.bed, True)
    request = target.requests[-1][1]
    assert request["wsCommand"] == "motor-command"
    unit = target.bed._unit
    assert request["request"] == {"speakerSync": {"action": "on", "position": {"side": unit}}}
    assert target.states["sleeptracker_speaker_sync"] is True
    reply_with(target, {"details": {"body": {"snapshots": [{"speakerSync": False}]}}})
    await spec.set_fn(target.bed, False)
    assert target.requests[-1][1]["request"]["speakerSync"]["action"] == "off"
    assert target.states["sleeptracker_speaker_sync"] is False
    await target.bed.stop_notify()
    for other in ("ergo", "ergo_smart", "slim", "slim_smart"):
        assert not Processor(model=other).bed.controller_switch_specs


def moving_processor(target: Processor, *, head: int, limit: int = 13902, step: int = 3000):
    """Move the head toward its pulseCounts target by one step per status read (#1668)."""
    motor = {"position": head, "target": head}
    original = target.client.write_gatt_char.side_effect

    async def write(char, data, response):
        if char.uuid != p.CONTROL_UUID:
            return await original(char, data, response)
        if (payload := target.outgoing[char.uuid].feed(bytes(data))) is None:
            return
        value = json.loads(payload)
        target.requests.append((char.uuid, value))
        if value["wsCommand"] == "motor-animation":
            settings = value["request"]["statement"]["statements"][0]["command"]["pulseCounts"]
            motor["target"] = min(settings["pulseCountSettings"][0]["pulseCount"], limit)
        elif value["wsCommand"] == "motor-status":
            gap = motor["target"] - motor["position"]
            motor["position"] += max(-step, min(step, gap))
        snapshot = {"head": {"motor": {"pulseCount": motor["position"]}}}
        reply = {"details": {"body": {"snapshots": [snapshot]}}}
        for frame in p.frames(json.dumps(reply).encode(), 500):
            target.receivers[char.uuid](char, bytearray(frame))

    target.client.write_gatt_char.side_effect = write


def position_number(target: Processor, key: str = "sleeptracker_back_position"):
    return next(s for s in target.bed.controller_number_specs if s.key == key)


@pytest.mark.parametrize(
    ("requested", "reached", "reads"), [(10426, 10426, 2), (20000, 13902, 4), (4830, 4830, 1)]
)
async def test_position_target_moves_and_reads_until_the_motor_settles(
    requested, reached, reads
) -> None:
    target = Processor(model="activebreeze_small")
    await target.bed.start_notify()
    moving_processor(target, head=6136 if requested != 4830 else 4830)
    target.requests.clear()
    with patch("custom_components.adjustable_bed.beds.sleeptracker.controller.SEEK_POLL_SECONDS", 0):
        await position_number(target).set_fn(target.bed, requested)
    sent = [value for _, value in target.requests]
    assert sent[0] == json.loads(p.seek("head", requested, 2, "session-secret"))
    assert [value["wsCommand"] for value in sent[1:]] == ["motor-status"] * reads
    assert target.states["sleeptracker_head_pulse_count"] == reached


async def test_stop_or_another_command_ends_a_position_target_with_stop_all() -> None:
    target = Processor(model="ergo_prosmart")
    await target.bed.start_notify()
    moving_processor(target, head=0)
    target.requests.clear()
    move = asyncio.create_task(
        position_number(target, "sleeptracker_legs_position").set_fn(target.bed, 8000)
    )
    while "sleeptracker_head_pulse_count" not in target.states:
        await asyncio.sleep(0)
    # STOP arrives while the motor travels and the move waits for its next read.
    target.coordinator.cancel_command.set()
    await move
    sent = [value for _, value in target.requests]
    assert [value["wsCommand"] for value in sent] == ["motor-animation", "motor-command"]
    assert sent[1]["request"] == {"stop": {"action": "all", "position": {"side": 2}}}


@pytest.mark.parametrize(
    ("model", "numbers", "sensors"),
    [
        ("activebreeze_small", {"back", "legs"}, {"lumbar"}),
        ("slim_prosmart", {"back", "legs"}, {"lumbar"}),
        ("ergo_smart", set(), {"head", "foot", "lumbar"}),
        ("unknown", set(), {"head", "foot"}),
    ],
)
def test_premium_layouts_set_back_and_legs_and_read_the_rest(model, numbers, sensors) -> None:
    bed = Processor(model=model).bed
    assert not any(s.cancel_running for s in bed.controller_number_specs if s.key.endswith("_position"))
    assert {
        s.key.removeprefix("sleeptracker_").removesuffix("_position")
        for s in bed.controller_number_specs
        if s.key.endswith("_position")
    } == numbers
    assert {
        s.key.removeprefix("sleeptracker_").removesuffix("_pulse_count")
        for s in bed.controller_state_sensor_specs
        if s.key.endswith("_pulse_count")
    } == sensors


@pytest.mark.parametrize("end", ["cancelled", "deadline"])
async def test_an_unfinished_position_target_stops_the_motor(end) -> None:
    target = Processor(model="activebreeze_small")
    await target.bed.start_notify()
    moving_processor(target, head=0, step=1)
    target.requests.clear()
    module = "custom_components.adjustable_bed.beds.sleeptracker.controller"
    with (
        patch(module + ".SEEK_POLL_SECONDS", 0),
        patch(module + ".SEEK_TIMEOUT_SECONDS", 0.05 if end == "deadline" else 60),
    ):
        move = asyncio.create_task(position_number(target).set_fn(target.bed, 13000))
        if end == "cancelled":
            # Another command's scheduler cancels the move while it waits.
            while "sleeptracker_head_pulse_count" not in target.states:
                await asyncio.sleep(0)
            move.cancel()
            with pytest.raises(asyncio.CancelledError):
                await move
        else:
            await move
    last = target.requests[-1][1]
    assert last["request"] == {"stop": {"action": "all", "position": {"side": 2}}}
    assert target.states["sleeptracker_head_pulse_count"] < 13000


async def coordinator_wait(target: Processor, command) -> None:
    """Run a command as the coordinator does, so STOP both wakes and cancels it."""
    await AdjustableBedCoordinator._async_wait_for_controller_operation(
        MagicMock(),
        asyncio.create_task(command),
        cancel_event=target.coordinator.cancel_command,
        operation_name="command",
        raise_on_cancel=False,
    )


@pytest.mark.parametrize("moment", ["target", "failed_read", "timed_move"])
async def test_coordinator_stop_does_not_cut_off_a_release(moment) -> None:
    """STOP between a target's reads, or while a command already writes its release."""
    target = Processor(model="activebreeze_small")
    target.coordinator.motor_pulse_delay_ms = 100
    await target.bed.start_notify()
    target.requests.clear()
    # The command gives up on this request and releases, so every later frame is the release's.
    unanswered = {"failed_read": "motor-status", "timed_move": "motor-command"}.get(moment)
    releasing = asyncio.Event()
    reply = {"details": {"body": {"snapshots": [{"head": {"motor": {"pulseCount": 1000}}}]}}}

    async def slow_write(char, data, response):
        if target.requests and target.requests[-1][1]["wsCommand"] == unanswered:
            releasing.set()
        await asyncio.sleep(0.001)
        if (payload := target.outgoing[char.uuid].feed(bytes(data))) is None:
            return
        value = json.loads(payload)
        target.requests.append((char.uuid, value))
        if value["wsCommand"] != unanswered:
            for frame in p.frames(json.dumps(reply).encode(), 500):
                target.receivers[char.uuid](char, bytearray(frame))

    target.client.write_gatt_char.side_effect = slow_write
    module = "custom_components.adjustable_bed.beds.sleeptracker.controller"
    with (
        patch(module + ".SEEK_POLL_SECONDS", 60 if moment == "target" else 0),
        patch(module + ".REPLY_TIMEOUT", 0.3),
    ):
        command = (
            target.bed.move_back_up()
            if moment == "timed_move"
            else position_number(target).set_fn(target.bed, 13000)
        )
        running = asyncio.create_task(coordinator_wait(target, command))
        if moment == "target":
            while "sleeptracker_head_pulse_count" not in target.states:
                await asyncio.sleep(0)
        else:
            await releasing.wait()
        target.coordinator.cancel_command.set()
        await asyncio.wait_for(running, timeout=5)
    # A request is recorded once its last frame has arrived.
    request = target.requests[-1][1].get("request")
    if moment == "timed_move":
        assert request["movement"]["action"] == "stop"
    else:
        assert request == {"stop": {"action": "all", "position": {"side": 2}}}


async def test_a_release_on_a_dead_link_does_not_hold_up_stop() -> None:
    async def never(char, data, response):
        await asyncio.Event().wait()

    target = Processor(model="activebreeze_small")
    await target.bed.start_notify()
    moving_processor(target, head=0)
    module = "custom_components.adjustable_bed.beds.sleeptracker.controller"
    with patch(module + ".RELEASE_TIMEOUT", 0.02):
        move = position_number(target).set_fn(target.bed, 13000)
        running = asyncio.create_task(coordinator_wait(target, move))
        while "sleeptracker_head_pulse_count" not in target.states:
            await asyncio.sleep(0)
        target.client.write_gatt_char.side_effect = never
        target.coordinator.cancel_command.set()
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(running, timeout=5)
    # STOP now reconnects and sends its own.
    assert not target.client.is_connected
