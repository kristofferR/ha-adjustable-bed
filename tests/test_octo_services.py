"""Focused service exposure tests for OCTO PIN enrollment and reset."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import voluptuous as vol
from bleak import BleakClient
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed.beds.entity_specs import ControllerHoldSpec
from custom_components.adjustable_bed.beds.octo.controller import (
    OCTO_FEATURE_MEMCOUNT,
    OCTO_MOTOR_HEAD,
    OCTO_PROTOCOL_HOLD_INTERVAL_MS,
    OCTO_SYSTEM_PIN_AUTH,
    OCTO_SYSTEM_PIN_CLEARED,
    OctoCapabilityRecord,
    OctoController,
)
from custom_components.adjustable_bed.button import ControllerActionButton
from custom_components.adjustable_bed.const import (
    BED_TYPE_OCTO,
    CONF_BED_TYPE,
    CONF_DISABLE_ANGLE_SENSING,
    CONF_OCTO_PIN,
    CONF_PAIR_ID,
    CONF_PAIR_MODE,
    CONF_PROTOCOL_VARIANT,
    DOMAIN,
    OCTO_PIN_KEEPALIVE_INTERVAL,
    OCTO_VARIANT_STANDARD,
    PAIR_MODE_SINGLE_ADDRESS,
    SIDE_BOTH,
    SIDE_LEFT,
    SIDE_RIGHT,
)
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.cover import AdjustableBedCover, _build_cover_description
from custom_components.adjustable_bed.paired_coordinator import SingleAddressPairedCoordinator
from custom_components.adjustable_bed.services import async_register_services
from tests.error_helpers import raises_key


async def _target(
    hass: HomeAssistant,
    *,
    mock_executor: bool = True,
) -> tuple[MockConfigEntry, AdjustableBedCoordinator, OctoController]:
    """Create a disconnected controller fixture; service writes are mocked."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="OCTO test",
        data={
            CONF_ADDRESS: "AA:BB:CC:DD:EE:FF",
            CONF_NAME: "OCTO test",
            CONF_BED_TYPE: BED_TYPE_OCTO,
            CONF_PROTOCOL_VARIANT: OCTO_VARIANT_STANDARD,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_OCTO_PIN: "",
        },
        unique_id="AA:BB:CC:DD:EE:FF",
    )
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    controller = OctoController(coordinator)
    controller._session_ready = True
    controller._pin_feature_active = True
    controller._has_pin = False
    controller._pin_locked = False
    coordinator._controller = controller

    if mock_executor:

        async def execute(command, **_kwargs):
            await command(controller)

        coordinator.async_execute_controller_command = AsyncMock(side_effect=execute)
    return entry, coordinator, controller


def _register_service_device(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    coordinator: AdjustableBedCoordinator | SingleAddressPairedCoordinator,
) -> dr.DeviceEntry:
    """Register a real service target for direct Home Assistant dispatch."""
    entry.mock_state(hass, ConfigEntryState.LOADED)
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
    return dr.async_get(hass).async_get_or_create_from_info(
        config_entry_id=entry.entry_id, device_info=coordinator.device_info
    )


def _install_fake_connected_octosession(
    monkeypatch: pytest.MonkeyPatch,
    coordinator: AdjustableBedCoordinator,
    controller: OctoController,
    *,
    first_connection_started: asyncio.Event | None = None,
    resume_first_connection: asyncio.Event | None = None,
) -> list[bytes]:
    """Keep coordinator admission real while replacing only radio I/O."""
    writes: list[bytes] = []
    client = SimpleNamespace(is_connected=True, disconnect=AsyncMock())
    ensure_calls = 0

    async def ensure_connected(reset_timer: bool = True, **_kwargs: object) -> bool:
        nonlocal ensure_calls
        del reset_timer
        ensure_calls += 1
        if ensure_calls == 1 and first_connection_started is not None:
            assert resume_first_connection is not None
            first_connection_started.set()
            await resume_first_connection.wait()
        coordinator._client = client
        coordinator._controller = controller
        coordinator._ready = True
        return True

    async def write_command(
        command: bytes,
        _repeat_count: int = 1,
        _repeat_delay_ms: int = 100,
        _cancel_event: asyncio.Event | None = None,
    ) -> None:
        writes.append(command)

    monkeypatch.setattr(coordinator, "async_ensure_connected", ensure_connected)
    monkeypatch.setattr(coordinator, "_async_refresh_controller_auth", AsyncMock())
    monkeypatch.setattr(coordinator, "_reset_disconnect_timer", lambda: None)
    monkeypatch.setattr(controller, "write_command", write_command)
    return writes


@dataclass
class _VirtualOctoClock:
    elapsed_ms: int = 0
    command_task: asyncio.Task[object] | None = None
    packets: list[bytes] = field(default_factory=list)
    motor_times: list[int] = field(default_factory=list)
    memory_times: list[int] = field(default_factory=list)
    pin_times: list[int] = field(default_factory=list)
    pin_owned_lane: list[bool] = field(default_factory=list)
    context_cancel_event: asyncio.Event | None = None


async def _active_octo_service_target(
    hass: HomeAssistant,
    client: MagicMock,
    *,
    pin: str,
) -> tuple[MockConfigEntry, AdjustableBedCoordinator, OctoController, dr.DeviceEntry]:
    """Register a real service target backed by the current mocked GATT client."""
    await async_register_services(hass)
    entry, coordinator, controller = await _target(hass, mock_executor=False)
    coordinator._client = cast(BleakClient, client)
    coordinator._ready = True
    controller._session_ready = True
    controller._features_complete.set()
    controller._capability_records_authoritative = True
    controller._pin = pin
    controller._pin_feature_active = True
    controller._has_pin = bool(pin)
    controller._pin_locked = False
    controller._memory_count = 1
    client.is_connected = True
    device = _register_service_device(hass, entry, coordinator)
    return entry, coordinator, controller, device


def _native_octo_cover(
    coordinator: AdjustableBedCoordinator, controller: OctoController
) -> AdjustableBedCover:
    cover = AdjustableBedCover(
        coordinator, _build_cover_description(controller.motor_control_specs[0])
    )
    cover.async_write_ha_state = MagicMock()
    return cover


def _install_virtual_octo_clock(
    monkeypatch: pytest.MonkeyPatch,
    coordinator: AdjustableBedCoordinator,
    controller: OctoController,
    client: MagicMock,
    *,
    after_write: Callable[[bytes, int], Awaitable[None]] | None = None,
) -> _VirtualOctoClock:
    """Keep the real command lane/GATT path while advancing hold delays virtually."""
    state = _VirtualOctoClock()
    real_sleep = asyncio.sleep
    real_wait_for = asyncio.wait_for
    real_loop = asyncio.get_running_loop()
    motor_packet = controller._build_packet([0x02, 0x70], [OCTO_MOTOR_HEAD])
    memory_packet = controller._build_packet([0x02, 0x72], [0])
    pin_packet = controller._build_packet([0x20, OCTO_SYSTEM_PIN_AUTH], [1, 2, 3, 4])

    async def observe_write(_uuid: str, packet: bytes, *, response: bool) -> None:
        assert response is False
        current = asyncio.current_task()
        if current is not None:
            state.command_task = cast(asyncio.Task[object], current)
            if state.context_cancel_event is None:
                state.context_cancel_event = coordinator.cancel_command
        state.packets.append(packet)
        if packet == motor_packet:
            state.motor_times.append(state.elapsed_ms)
        elif packet == memory_packet:
            state.memory_times.append(state.elapsed_ms)
        elif packet == pin_packet:
            state.pin_times.append(state.elapsed_ms)
            state.pin_owned_lane.append(coordinator._command_lock.locked())
        if after_write is not None:
            await after_write(packet, len(state.packets))

    async def virtual_sleep(delay: float) -> None:
        if asyncio.current_task() is state.command_task:
            state.elapsed_ms += round(delay * 1000)
            await real_sleep(0)
        else:
            await real_sleep(delay)

    async def virtual_wait_for(awaitable, timeout=None):
        if asyncio.current_task() is state.command_task and timeout is not None:
            frame = getattr(awaitable, "cr_frame", None)
            event = frame.f_locals.get("self") if frame is not None else None
            if event is coordinator.cancel_command:
                close = getattr(awaitable, "close", None)
                if callable(close):
                    close()
                if event.is_set():
                    return True
                state.elapsed_ms += round(timeout * 1000)
                raise TimeoutError
        return await real_wait_for(awaitable, timeout=timeout)

    class VirtualLoopTime:
        def time(self) -> float:
            return state.elapsed_ms / 1000

        def __getattr__(self, name: str) -> object:
            return getattr(real_loop, name)

    client.write_gatt_char.side_effect = observe_write
    monkeypatch.setattr(asyncio, "sleep", virtual_sleep)
    monkeypatch.setattr(asyncio, "wait_for", virtual_wait_for)
    monkeypatch.setattr(asyncio, "get_running_loop", lambda: VirtualLoopTime())
    return state


@pytest.mark.parametrize(("motor_count", "motor"), [(1, "tv_lift"), (2, "back")])
@pytest.mark.parametrize(
    ("pulse_count", "pulse_delay", "elapsed_since_auth_ms", "expected_refreshes"),
    [(99, 350, 0, 1), (99, 500, 20_000, 2), (1, 350, 20_000, 0)],
)
async def test_native_octo_cover_preserves_pulses_and_refreshes_pin_in_lane(
    hass: HomeAssistant,
    mock_bleak_client: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    motor_count: int,
    motor: str,
    pulse_count: int,
    pulse_delay: int,
    elapsed_since_auth_ms: int,
    expected_refreshes: int,
) -> None:
    _entry, coordinator, controller, _device = await _active_octo_service_target(
        hass, mock_bleak_client, pin="1234"
    )
    coordinator._motor_pulse_count = pulse_count
    coordinator._motor_pulse_delay_ms = pulse_delay
    controller._discovered_motor_count = motor_count
    spec = next(spec for spec in controller.motor_control_specs if spec.key == motor)
    cover = AdjustableBedCover(coordinator, _build_cover_description(spec))
    cover.async_write_ha_state = MagicMock()
    state = _install_virtual_octo_clock(monkeypatch, coordinator, controller, mock_bleak_client)
    state.elapsed_ms = elapsed_since_auth_ms
    controller._pin_last_auth_at = 0

    await cover.async_open_cover()

    assert len(state.motor_times) == pulse_count
    assert all(
        current - previous == pulse_delay
        for previous, current in zip(state.motor_times, state.motor_times[1:], strict=False)
    )
    assert len(state.pin_times) == expected_refreshes
    assert state.pin_owned_lane == [True] * expected_refreshes
    assert state.pin_times == [25_000 * (index + 1) for index in range(expected_refreshes)]
    assert state.elapsed_ms == elapsed_since_auth_ms + (pulse_count - 1) * pulse_delay
    assert state.packets[-1] == controller._build_packet([0x02, 0x73])


@pytest.mark.parametrize(
    ("service", "pin", "duration", "expected_refreshes"),
    [
        ("hold_control", "1234", 60, 2),
        ("goto_preset", "1234", 60, 2),
        ("hold_control", "1234", 1, 0),
        ("hold_control", "", 60, 0),
    ],
)
async def test_registered_octo_motor_and_memory_holds_refresh_pin_in_lane(
    hass: HomeAssistant,
    mock_bleak_client: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    service: str,
    pin: str,
    duration: int,
    expected_refreshes: int,
) -> None:
    """Real HA hold and recall services refresh only when due, inside their lane."""
    _entry, coordinator, controller, device = await _active_octo_service_target(
        hass, mock_bleak_client, pin=pin
    )
    state = _install_virtual_octo_clock(monkeypatch, coordinator, controller, mock_bleak_client)

    data: dict[str, object] = {"device_id": device.id, "duration": duration}
    if service == "hold_control":
        data["control"] = "back_up"
    else:
        data["preset"] = 1
    await hass.services.async_call(DOMAIN, service, data, blocking=True)

    motor_packet = controller._build_packet([0x02, 0x70], [OCTO_MOTOR_HEAD])
    memory_packet = controller._build_packet([0x02, 0x72], [0])
    pin_packet = controller._build_packet([0x20, OCTO_SYSTEM_PIN_AUTH], [1, 2, 3, 4])
    pin_set_packet = controller._build_packet([0x20, 0x41], [1, 2, 3, 4])
    stop_packet = controller._build_packet([0x02, 0x73])
    expected_move = motor_packet if service == "hold_control" else memory_packet
    assert state.packets.count(expected_move) == (172 if duration == 60 else 3)
    assert state.packets.count(pin_packet) == expected_refreshes
    assert pin_set_packet not in state.packets
    assert state.packets[-1] == stop_packet
    assert state.pin_owned_lane == [True] * expected_refreshes
    assert len(state.pin_times) == expected_refreshes
    if expected_refreshes:
        assert 0 < state.pin_times[0] <= OCTO_PIN_KEEPALIVE_INTERVAL * 1000
    assert all(
        current - previous <= OCTO_PIN_KEEPALIVE_INTERVAL * 1000
        for previous, current in zip(state.pin_times, state.pin_times[1:], strict=False)
    )
    assert state.elapsed_ms == duration * 1000
    assert all(
        current - previous == OCTO_PROTOCOL_HOLD_INTERVAL_MS
        for previous, current in zip(state.motor_times, state.motor_times[1:], strict=False)
    )


@pytest.mark.parametrize("route", ["hold_control", "goto_preset", "native_cover"])
@pytest.mark.parametrize("reported", ["inactive", "no_pin", "no_record", "cleared_during_hold"])
async def test_saved_octo_pin_is_not_sent_to_a_pinless_receiver(
    hass: HomeAssistant,
    mock_bleak_client: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    route: str,
    reported: str,
) -> None:
    """A saved PIN alone must not trigger authentication during movement."""
    _entry, coordinator, controller, device = await _active_octo_service_target(
        hass, mock_bleak_client, pin="1234"
    )
    if reported == "inactive":
        controller._pin_feature_active = False
        controller._has_pin = None
    elif reported == "no_pin":
        controller._has_pin = False
    elif reported == "no_record":
        controller._pin_feature_active = controller._has_pin = None

    async def report_clear(_packet: bytes, count: int) -> None:
        if reported == "cleared_during_hold" and count == 1:
            controller._handle_pin_notification(OCTO_SYSTEM_PIN_CLEARED, [])

    state = _install_virtual_octo_clock(
        monkeypatch, coordinator, controller, mock_bleak_client, after_write=report_clear
    )
    if route == "native_cover":
        coordinator._motor_pulse_count = 80
        coordinator._motor_pulse_delay_ms = 350
        await _native_octo_cover(coordinator, controller).async_open_cover()
    else:
        action = {"control": "back_up"} if route == "hold_control" else {"preset": 1}
        await hass.services.async_call(
            DOMAIN, route, {"device_id": device.id, "duration": 26, **action}, blocking=True
        )

    pulses = state.memory_times if route == "goto_preset" else state.motor_times
    assert pulses[-1] > OCTO_PIN_KEEPALIVE_INTERVAL * 1000
    assert not state.pin_times
    assert state.packets[-1] == controller._build_packet([0x02, 0x73])


@pytest.mark.parametrize(
    ("service", "elapsed_since_auth_ms", "expected_refreshes"),
    [
        ("hold_control", 0, 2),
        ("goto_preset", 0, 2),
        ("hold_control", 20_000, 3),
        ("goto_preset", 20_000, 3),
        ("native_cover", 0, 2),
        ("native_cover", 20_000, 2),
    ],
)
async def test_registered_octo_hold_refresh_uses_monotonic_due_time(
    hass: HomeAssistant,
    mock_bleak_client: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    service: str,
    elapsed_since_auth_ms: int,
    expected_refreshes: int,
) -> None:
    """Registered holds include GATT cost and time since the prior PIN write."""
    _entry, coordinator, controller, device = await _active_octo_service_target(
        hass, mock_bleak_client, pin="1234"
    )
    state = None

    async def account_for_gatt_time(_packet: bytes, _count: int) -> None:
        assert state is not None
        state.elapsed_ms += 200

    state = _install_virtual_octo_clock(
        monkeypatch,
        coordinator,
        controller,
        mock_bleak_client,
        after_write=account_for_gatt_time,
    )
    if elapsed_since_auth_ms:
        state.elapsed_ms = elapsed_since_auth_ms
        controller._pin_last_auth_at = 0

    data: dict[str, object] = {"device_id": device.id, "duration": 60}
    data["control" if service == "hold_control" else "preset"] = (
        "back_up" if service == "hold_control" else 1
    )

    if service == "native_cover":
        coordinator._motor_pulse_count = 99
        await _native_octo_cover(coordinator, controller).async_open_cover()
        assert len(state.motor_times) == 99
    else:
        await hass.services.async_call(DOMAIN, service, data, blocking=True)

    assert len(state.pin_times) == expected_refreshes
    assert state.pin_times[0] <= OCTO_PIN_KEEPALIVE_INTERVAL * 1000 + 200
    assert all(
        current - previous <= OCTO_PIN_KEEPALIVE_INTERVAL * 1000 + 200
        for previous, current in zip(state.pin_times, state.pin_times[1:], strict=False)
    ), state.pin_times
    assert state.pin_owned_lane == [True] * expected_refreshes
    operation_times = state.memory_times if service == "goto_preset" else state.motor_times
    assert operation_times
    assert operation_times[-1] < elapsed_since_auth_ms + 60_000
    assert all(
        current - previous >= OCTO_PROTOCOL_HOLD_INTERVAL_MS
        for previous, current in zip(operation_times, operation_times[1:], strict=False)
    )
    assert state.packets[-1] == controller._build_packet([0x02, 0x73])


@pytest.mark.parametrize("native", [False, True])
async def test_registered_stop_cancels_long_octo_hold_before_in_lane_refresh(
    hass: HomeAssistant,
    mock_bleak_client: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    native: bool,
) -> None:
    """STOP cancels the admitted hold, which sends cleanup without late auth."""
    _entry, coordinator, controller, device = await _active_octo_service_target(
        hass, mock_bleak_client, pin="1234"
    )
    first_write = asyncio.Event()
    release_write = asyncio.Event()
    motor_packet = controller._build_packet([0x02, 0x70], [OCTO_MOTOR_HEAD])
    observed_motor = False

    async def pause_after_first_motor(packet: bytes, _count: int) -> None:
        nonlocal observed_motor
        if packet == motor_packet and not observed_motor:
            observed_motor = True
            first_write.set()
            await release_write.wait()

    state = _install_virtual_octo_clock(
        monkeypatch,
        coordinator,
        controller,
        mock_bleak_client,
        after_write=pause_after_first_motor,
    )
    coordinator._motor_pulse_count = 99
    movement = (
        _native_octo_cover(coordinator, controller).async_open_cover()
        if native
        else hass.services.async_call(
            DOMAIN,
            "hold_control",
            {"device_id": device.id, "control": "back_up", "duration": 60},
            blocking=True,
        )
    )
    hold = asyncio.create_task(movement)
    await first_write.wait()
    stop = asyncio.create_task(
        hass.services.async_call(DOMAIN, "stop_all", {"device_id": device.id}, blocking=True)
    )
    for _ in range(20):
        if state.context_cancel_event is not None and state.context_cancel_event.is_set():
            break
        await asyncio.sleep(0)
    assert state.context_cancel_event is not None and state.context_cancel_event.is_set()
    release_write.set()
    await hold
    await stop

    pin_packet = controller._build_packet([0x20, OCTO_SYSTEM_PIN_AUTH], [1, 2, 3, 4])
    stop_packet = controller._build_packet([0x02, 0x73])
    assert state.packets.count(motor_packet) == 1
    assert pin_packet not in state.packets
    assert stop_packet in state.packets


@pytest.mark.parametrize("change", ["session", "controller", "client"])
@pytest.mark.parametrize("native", [False, True])
async def test_long_octo_hold_does_not_refresh_or_move_after_link_identity_changes(
    hass: HomeAssistant,
    mock_bleak_client: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
    native: bool,
) -> None:
    """A stale held controller never authenticates or moves on a replacement link."""
    _entry, coordinator, controller, device = await _active_octo_service_target(
        hass, mock_bleak_client, pin="1234"
    )
    coordinator._motor_pulse_count = 99
    refresh_chunk = OCTO_PIN_KEEPALIVE_INTERVAL * 1000 // OCTO_PROTOCOL_HOLD_INTERVAL_MS
    replacement_client = MagicMock() if change == "client" else None
    if replacement_client is not None:
        replacement_client.is_connected = True
        replacement_client.write_gatt_char = AsyncMock()
        replacement_client.services = ()
    replacement_controller = OctoController(coordinator, pin="1234")
    replacement_controller._session_ready = True
    motor_packet = controller._build_packet([0x02, 0x70], [OCTO_MOTOR_HEAD])
    motor_count = 0

    async def replace_after_first_refresh_window(packet: bytes, _count: int) -> None:
        nonlocal motor_count
        if packet != motor_packet:
            return
        motor_count += 1
        if motor_count != refresh_chunk:
            return
        if change == "session":
            controller.on_disconnect()
        elif change == "controller":
            coordinator._controller = replacement_controller
        else:
            assert replacement_client is not None
            coordinator._client = cast(BleakClient, replacement_client)

    state = _install_virtual_octo_clock(
        monkeypatch,
        coordinator,
        controller,
        mock_bleak_client,
        after_write=replace_after_first_refresh_window,
    )
    with pytest.raises(ConnectionError, match="OCTO session changed during held operation"):
        await (
            _native_octo_cover(coordinator, controller).async_open_cover()
            if native
            else hass.services.async_call(
                DOMAIN,
                "hold_control",
                {"device_id": device.id, "control": "back_up", "duration": 60},
                blocking=True,
            )
        )

    pin_packet = controller._build_packet([0x20, OCTO_SYSTEM_PIN_AUTH], [1, 2, 3, 4])
    assert state.packets.count(motor_packet) == refresh_chunk
    assert pin_packet not in state.packets
    if replacement_client is not None:
        replacement_packets = [
            call.args[1] for call in replacement_client.write_gatt_char.call_args_list
        ]
        assert replacement_packets == [controller._build_packet([0x02, 0x73])]


async def test_octo_enroll_pin_requires_matching_four_ascii_digits(
    hass: HomeAssistant,
) -> None:
    await async_register_services(hass)
    _entry, coordinator, controller = await _target(hass)
    write = AsyncMock()
    controller._write_octo_command = write

    with patch(
        "custom_components.adjustable_bed.beds.octo.services._call_targets",
        return_value=[(coordinator, SIDE_BOTH)],
    ):
        with pytest.raises(ServiceValidationError, match="do not match"):
            await hass.services.async_call(
                DOMAIN,
                "octo_enroll_pin",
                {
                    "device_id": "octo-device",
                    CONF_OCTO_PIN: "1234",
                    "octo_pin_confirmation": "1235",
                },
                blocking=True,
            )

        with raises_key("pin_invalid", ServiceValidationError):
            await hass.services.async_call(
                DOMAIN,
                "octo_enroll_pin",
                {
                    "device_id": "octo-device",
                    CONF_OCTO_PIN: "１２３４",
                    "octo_pin_confirmation": "１２３４",
                },
                blocking=True,
            )

    write.assert_not_awaited()
    assert _entry.data[CONF_OCTO_PIN] == ""


async def test_octo_enroll_pin_sends_and_persists_one_physical_receiver(
    hass: HomeAssistant,
) -> None:
    await async_register_services(hass)
    entry, coordinator, controller = await _target(hass)
    write = AsyncMock()
    controller._write_octo_command = write

    with patch(
        "custom_components.adjustable_bed.beds.octo.services._call_targets",
        return_value=[(coordinator, SIDE_BOTH)],
    ):
        await hass.services.async_call(
            DOMAIN,
            "octo_enroll_pin",
            {
                "device_id": "octo-device",
                CONF_OCTO_PIN: "0369",
                "octo_pin_confirmation": "0369",
            },
            blocking=True,
        )

    write.assert_awaited_once()
    assert write.await_args.args == ([0x20, 0x41], [0, 3, 6, 9])
    assert isinstance(write.await_args.kwargs["cancel_event"], asyncio.Event)
    assert entry.data[CONF_OCTO_PIN] == "0369"
    assert controller._pin == "0369"
    command_kwargs = coordinator.async_execute_controller_command.await_args.kwargs
    assert command_kwargs["cancel_running"] is False
    assert command_kwargs["resource"] == "configuration"


async def test_octo_enroll_pin_from_single_address_side_updates_physical_owner(
    hass: HomeAssistant,
) -> None:
    """The side proxy authenticates, while PIN state belongs to its physical link."""
    await async_register_services(hass)
    entry, inner, controller = await _target(hass)
    hass.config_entries.async_update_entry(
        entry,
        data={**entry.data, CONF_PAIR_ID: "paired-octo"},
    )
    paired = SingleAddressPairedCoordinator(hass, entry, inner)
    write = AsyncMock()
    controller._write_octo_command = write

    with patch(
        "custom_components.adjustable_bed.beds.octo.services._call_targets",
        return_value=[(paired, SIDE_LEFT)],
    ):
        await hass.services.async_call(
            DOMAIN,
            "octo_enroll_pin",
            {
                "device_id": "octo-device",
                CONF_OCTO_PIN: "0420",
                "octo_pin_confirmation": "0420",
            },
            blocking=True,
        )

    write.assert_awaited_once()
    assert entry.data[CONF_OCTO_PIN] == "0420"
    assert inner.entry.data[CONF_OCTO_PIN] == "0420"
    assert controller._pin == "0420"


async def test_octo_enroll_pin_is_not_persisted_when_scheduler_skips_callback(
    hass: HomeAssistant,
) -> None:
    """A normal scheduler return without executing the write is not completion."""
    await async_register_services(hass)
    entry, coordinator, controller = await _target(hass)
    controller._write_octo_command = AsyncMock()
    coordinator.async_execute_controller_command = AsyncMock(return_value=None)

    with (
        patch(
            "custom_components.adjustable_bed.beds.octo.services._call_targets",
            return_value=[(coordinator, SIDE_BOTH)],
        ),
        raises_key("action_stopped", ServiceValidationError),
    ):
        await hass.services.async_call(
            DOMAIN,
            "octo_enroll_pin",
            {
                "device_id": "octo-device",
                CONF_OCTO_PIN: "0369",
                "octo_pin_confirmation": "0369",
            },
            blocking=True,
        )

    controller._write_octo_command.assert_not_awaited()
    assert entry.data[CONF_OCTO_PIN] == ""
    assert controller._pin == ""


async def test_octo_memory_action_specs_publish_card_metadata_for_standalone_and_side(
    hass: HomeAssistant,
) -> None:
    """Real Octo slots feed stable memory buckets and bounded held recall."""
    entry, coordinator, controller = await _target(hass)
    controller._memory_count = 9
    controller._features_complete.set()

    recall_spec = next(
        spec for spec in controller.controller_button_specs if spec.key == "preset_memory_9"
    )
    save_spec = next(
        spec for spec in controller.controller_button_specs if spec.key == "program_memory_9"
    )
    assert recall_spec.translation_key == "preset_memory_9"
    assert recall_spec.hold == ControllerHoldSpec(
        control="memory_9", start_delay_ms=100, release_delay_ms=200
    )
    assert save_spec.translation_key == "program_memory_9"
    assert save_spec.hold is None

    standalone = ControllerActionButton(coordinator, recall_spec)
    assert standalone.unique_id.endswith("_preset_memory_9")
    assert standalone.extra_state_attributes == {
        "held_control": "memory_9",
        "hold_start_delay_ms": 100,
        "hold_release_delay_ms": 200,
        # The standard controller declares a renewable stream hold (#483).
        "hold_lease_mode": "stream",
    }

    hass.config_entries.async_update_entry(
        entry,
        data={**entry.data, CONF_PAIR_ID: "paired-octo"},
    )
    paired = SingleAddressPairedCoordinator(hass, entry, coordinator)
    left = paired.children[SIDE_LEFT]
    side_button = ControllerActionButton(left, recall_spec)
    assert side_button.unique_id.endswith("_preset_memory_9_left")
    assert side_button.translation_key == "preset_memory_9"
    assert {
        key: side_button.extra_state_attributes[key] for key in standalone.extra_state_attributes
    } == standalone.extra_state_attributes
    assert side_button.extra_state_attributes["bed_side"] == SIDE_LEFT


async def test_complete_memory_loss_retires_both_sides_dynamic_ids(
    hass: HomeAssistant,
) -> None:
    """Every dynamic slot above eight retires on each side of a shared controller."""
    from homeassistant.const import Platform
    from homeassistant.helpers import entity_registry as er

    from custom_components.adjustable_bed.const import CONF_PAIR_MODE, PAIR_MODE_SINGLE_ADDRESS
    from tests.test_entity_sweep import async_setup_platforms_and_sweep

    entry, inner, controller = await _target(hass)
    hass.config_entries.async_update_entry(
        entry,
        data={
            **entry.data,
            CONF_PAIR_ID: "paired-octo",
            CONF_PAIR_MODE: PAIR_MODE_SINGLE_ADDRESS,
        },
    )
    paired = SingleAddressPairedCoordinator(hass, entry, inner)
    left = paired.children[SIDE_LEFT]
    right = paired.children[SIDE_RIGHT]
    registry = er.async_get(hass)
    for runtime, slot in ((left, 9), (right, 9)):
        for key in (f"preset_memory_{slot}", f"program_memory_{slot}"):
            registry.async_get_or_create(
                "button",
                DOMAIN,
                runtime.entity_unique_id(key),
                config_entry=entry,
                suggested_object_id=f"octo_{runtime.entity_side}_{key}",
            )

    controller._memory_count = 1
    controller._pending_capability_records = {
        OCTO_FEATURE_MEMCOUNT: OctoCapabilityRecord(OCTO_FEATURE_MEMCOUNT, 0, b"\x01", 1, b"\x00")
    }
    controller._handle_feature_response([0xFF, 0xFF, 0xFF, 0, 0, 0])
    await async_setup_platforms_and_sweep(hass, entry, paired, (Platform.BUTTON,))

    for key in ("preset_memory_9", "program_memory_9"):
        for runtime in (left, right):
            assert registry.async_get_entity_id("button", DOMAIN, runtime.entity_unique_id(key)) is None

    slot_one = next(
        spec for spec in controller.controller_button_specs if spec.key == "preset_memory_1"
    )
    assert slot_one.translation_key == "preset_memory_1"


def test_combined_motor_button_keeps_controller_hold_metadata() -> None:
    """Paired motor buttons expose the same bounded hold contract as each side."""
    from unittest.mock import MagicMock

    from custom_components.adjustable_bed.beds.entity_specs import (
        ControllerMotorHoldSpec,
        MotorControlSpec,
    )
    from custom_components.adjustable_bed.button import PairedBedCombinedMotorButton

    coordinator = MagicMock(pair_id="paired-octo", device_info={}, connection_mode="concurrent")
    hold = ControllerMotorHoldSpec(
        up_control="back_up",
        down_control="back_down",
        start_delay_ms=100,
        release_delay_ms=100,
    )
    spec = MotorControlSpec(
        key="back",
        translation_key="back",
        open_fn=AsyncMock(),
        close_fn=AsyncMock(),
        stop_fn=AsyncMock(),
        hold=hold,
    )
    controller = SimpleNamespace(
        motor_control_specs=(spec,),
        held_control_options=("back_up", "back_down"),
    )
    coordinator.children = {
        SIDE_LEFT: SimpleNamespace(controller_side=None, bed_type=BED_TYPE_OCTO, capability_controller=controller),
        SIDE_RIGHT: SimpleNamespace(controller_side=None, bed_type=BED_TYPE_OCTO, capability_controller=controller),
    }

    button = PairedBedCombinedMotorButton(coordinator, spec, "up")

    assert button.extra_state_attributes == {
        "paired_hold_motor": "back",
        "paired_hold_side": SIDE_BOTH,
        "held_control": "back_up",
        "hold_start_delay_ms": 100,
        "hold_release_delay_ms": 100,
    }


async def test_octo_enroll_pin_rejects_multiple_selected_receivers(
    hass: HomeAssistant,
) -> None:
    await async_register_services(hass)
    _entry, coordinator, controller = await _target(hass)
    controller._write_octo_command = AsyncMock()

    with (
        patch(
            "custom_components.adjustable_bed.beds.octo.services._call_targets",
            return_value=[(coordinator, SIDE_BOTH), (coordinator, SIDE_BOTH)],
        ),
        raises_key("one_bed_only", ServiceValidationError),
    ):
        await hass.services.async_call(
            DOMAIN,
            "octo_enroll_pin",
            {
                "device_id": ["octo-device", "second-device"],
                CONF_OCTO_PIN: "1234",
                "octo_pin_confirmation": "1234",
            },
            blocking=True,
        )

    controller._write_octo_command.assert_not_awaited()


async def test_stop_during_paired_octo_hold_preflight_preserves_new_child_hold(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A left STOP invalidates its pending preflight without touching right or new work."""
    await async_register_services(hass)
    entry, inner, controller = await _target(hass, mock_executor=False)
    controller._features_complete.set()
    hass.config_entries.async_update_entry(
        entry,
        data={
            **entry.data,
            CONF_PAIR_ID: "paired-octo-admission",
            CONF_PAIR_MODE: PAIR_MODE_SINGLE_ADDRESS,
        },
    )
    paired = SingleAddressPairedCoordinator(hass, entry, inner)
    parent = _register_service_device(hass, entry, paired)

    inner._controller = None
    inner._offline_controller = None
    preflight_started = asyncio.Event()
    resume_preflight = asyncio.Event()
    _writes = _install_fake_connected_octosession(
        monkeypatch,
        inner,
        controller,
        first_connection_started=preflight_started,
        resume_first_connection=resume_preflight,
    )
    hold_calls: list[tuple[str, int]] = []
    new_hold_started = asyncio.Event()
    original_hold = controller.hold_control

    async def track_hold(control: str, duration_ms: int) -> None:
        hold_calls.append((control, duration_ms))
        new_hold_started.set()
        await original_hold(control, duration_ms)

    monkeypatch.setattr(controller, "hold_control", track_hold)
    right_generation = paired.pair_cancel_generation(SIDE_RIGHT, ("*",))

    def service(service: str, duration: float | None = None) -> asyncio.Task[object]:
        data: dict[str, object] = {"device_id": parent.id, "side": SIDE_LEFT}
        if duration is not None:
            data.update(control="back_up", duration=duration)
        return asyncio.create_task(hass.services.async_call(DOMAIN, service, data, blocking=True))

    old_hold: asyncio.Task[object] | None = None
    new_hold: asyncio.Task[object] | None = None
    try:
        old_hold = service("hold_control", 60)
        await asyncio.wait_for(preflight_started.wait(), timeout=2)

        await hass.services.async_call(
            DOMAIN,
            "stop_all",
            {"device_id": parent.id, "side": SIDE_LEFT},
            blocking=True,
        )
        new_hold = service("hold_control", 60)
        await asyncio.wait_for(new_hold_started.wait(), timeout=2)
        assert hold_calls == [("back_up", 60_000)]
        assert paired.pair_cancel_generation(SIDE_RIGHT, ("*",)) == right_generation

        resume_preflight.set()
        await old_hold

        assert hold_calls == [("back_up", 60_000)]
        assert not new_hold.done()

        await hass.services.async_call(
            DOMAIN,
            "stop_all",
            {"device_id": parent.id, "side": SIDE_LEFT},
            blocking=True,
        )
        await new_hold
    finally:
        resume_preflight.set()
        pending = [task for task in (old_hold, new_hold) if task is not None and not task.done()]
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)


async def test_stop_during_octo_scheduler_queue_wait_rejects_stale_hold_before_replacement(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A queued old hold cannot cancel a newer request when STOP wins the scheduler lock."""
    await async_register_services(hass)
    entry, coordinator, controller = await _target(hass, mock_executor=False)
    controller._features_complete.set()
    device = _register_service_device(hass, entry, coordinator)
    _writes = _install_fake_connected_octosession(monkeypatch, coordinator, controller)

    hold_calls: list[tuple[str, int]] = []
    new_hold_started = asyncio.Event()
    original_hold = controller.hold_control

    async def track_hold(control: str, duration_ms: int) -> None:
        hold_calls.append((control, duration_ms))
        new_hold_started.set()
        await original_hold(control, duration_ms)

    monkeypatch.setattr(controller, "hold_control", track_hold)

    scheduler = coordinator._command_scheduler
    first_handle_created = asyncio.Event()
    second_handle_created = asyncio.Event()
    command_handles = 0
    original_new_handle = scheduler._new_handle

    def observe_handle(intent, *args, **kwargs):
        nonlocal command_handles
        handle = original_new_handle(intent, *args, **kwargs)
        if intent.kind.value == "command":
            command_handles += 1
            if command_handles == 1:
                first_handle_created.set()
            elif command_handles == 2:
                second_handle_created.set()
        return handle

    monkeypatch.setattr(scheduler, "_new_handle", observe_handle)

    def hold() -> asyncio.Task[object]:
        return asyncio.create_task(
            hass.services.async_call(
                DOMAIN,
                "hold_control",
                {"device_id": device.id, "control": "back_up", "duration": 60},
                blocking=True,
            )
        )

    old_hold: asyncio.Task[object] | None = None
    new_hold: asyncio.Task[object] | None = None
    await scheduler._lock.acquire()
    try:
        old_hold = hold()
        await asyncio.wait_for(first_handle_created.wait(), timeout=2)

        await hass.services.async_call(
            DOMAIN,
            "stop_all",
            {"device_id": device.id},
            blocking=True,
        )
        assert scheduler.stop_epoch == 1
        new_hold = hold()
        await asyncio.wait_for(second_handle_created.wait(), timeout=2)
    finally:
        scheduler._lock.release()

    try:
        await asyncio.wait_for(new_hold_started.wait(), timeout=2)
        assert old_hold is not None and new_hold is not None
        await old_hold
        assert hold_calls == [("back_up", 60_000)]
        assert not new_hold.done()

        await hass.services.async_call(
            DOMAIN,
            "stop_all",
            {"device_id": device.id},
            blocking=True,
        )
        await new_hold
    finally:
        pending = [task for task in (old_hold, new_hold) if task is not None and not task.done()]
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)


async def test_octo_reset_requires_true_confirmation_and_routes_once(
    hass: HomeAssistant,
) -> None:
    await async_register_services(hass)
    _entry, coordinator, controller = await _target(hass)
    controller.reset_defaults = AsyncMock()

    with patch(
        "custom_components.adjustable_bed.beds.octo.services._call_targets",
        return_value=[(coordinator, SIDE_BOTH)],
    ):
        with pytest.raises(vol.Invalid):
            await hass.services.async_call(
                DOMAIN,
                "octo_reset_defaults",
                {"device_id": "octo-device", "confirmed": False},
                blocking=True,
            )
        with pytest.raises(vol.Invalid):
            await hass.services.async_call(
                DOMAIN,
                "octo_reset_defaults",
                {"device_id": "octo-device"},
                blocking=True,
            )
        await hass.services.async_call(
            DOMAIN,
            "octo_reset_defaults",
            {"device_id": "octo-device", "confirmed": True},
            blocking=True,
        )

    controller.reset_defaults.assert_awaited_once_with()


async def test_octo_lookup_hands_back_a_link_it_opened_for_the_wrong_controller(
    hass: HomeAssistant,
) -> None:
    """A connect that yields no Standard OCTO controller still restores the idle timer."""
    await async_register_services(hass)
    other = SimpleNamespace(requires_disconnected_transport=False)
    coordinator = MagicMock(spec=AdjustableBedCoordinator)
    coordinator.name = "Star2"
    coordinator.bed_type = BED_TYPE_OCTO
    coordinator.capability_controller = None
    coordinator.controller = None
    coordinator.is_connected = False
    coordinator.pairlink_peripheral = False

    async def connect(*, reset_timer: bool) -> bool:
        coordinator.controller = other
        coordinator.is_connected = True
        return True

    coordinator.async_ensure_connected = AsyncMock(side_effect=connect)

    with (
        patch(
            "custom_components.adjustable_bed.beds.octo.services._call_targets",
            return_value=[(coordinator, SIDE_BOTH)],
        ),
        raises_key("not_supported_by_bed", ServiceValidationError),
    ):
        await hass.services.async_call(
            DOMAIN,
            "octo_enroll_pin",
            {"device_id": "octo-device", CONF_OCTO_PIN: "1234", "octo_pin_confirmation": "1234"},
            blocking=True,
        )

    assert [call.kwargs for call in coordinator.async_ensure_connected.await_args_list] == [
        {"reset_timer": False},
        {"reset_timer": True},
    ]
