"""芝华仕 (CHEERS Bluetooth Bed Remote) 1.0 frames, timing, entities and setup."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from bleak.exc import BleakError
from homeassistant.const import CONF_ADDRESS
from homeassistant.exceptions import ServiceValidationError

from custom_components.adjustable_bed import (
    button,
    config_flow,
    const,
    cover,
    light,
    number,
    select,
)
from custom_components.adjustable_bed.beds.keeson.cheers_remote import (
    CheersRemoteController,
    select_writer,
)
from custom_components.adjustable_bed.beds.ore_comfort_bed import STATE_LEVEL, STATE_TIMER
from custom_components.adjustable_bed.detection import get_bed_type_options
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.setup_operation import OperationOutcome
from tests.form_helpers import finish_new_bed
from tests.hold_lease_wire import virtual_clock
from tests.test_config_flow import _fresh_gate
from tests.test_ore_comfort_bed import ADDRESS, _char, _controller

APP = const.KEESON_VARIANT_CHEERS_REMOTE
STOP = "e5fe160000000006"
PRESET_STOP = "e5fe160100000005"
RESET = "e5fe16ffffffff0a"
TIMER = {10: "e5fe1610000030c6", 20: "e5fe1610000031c5", 30: "e5fe1610000032c4"}
WAVE = ("e5fe1610000020d6", "e5fe1610000021d5", "e5fe1610000022d4", "e5fe1610000023d3")
HEAD = ("e5fe1610000010e6", "e5fe1610000011e5", "e5fe1610000012e4", "e5fe1610000013e3")
FOOT = ("e5fe1611000010e5", "e5fe1611000011e4", "e5fe1611000012e3", "e5fe1611000013e2")
FULL_STOP = [(0, PRESET_STOP), (0, STOP), (0, STOP), (100, STOP)]


def _release(at: int) -> list[tuple[int, str]]:
    return [(at, STOP), (at, STOP), (at + 100, STOP)]


async def _bed(hass, client) -> CheersRemoteController:
    controller = await _controller(hass, client, APP)
    assert isinstance(controller, CheersRemoteController)
    return controller


async def _entities(hass, controller) -> dict[str, Any]:
    coordinator = controller._coordinator
    hass.data.setdefault(const.DOMAIN, {})[coordinator.entry.entry_id] = coordinator
    found: list[Any] = []
    for platform in (button, cover, light, number, select):
        await platform.async_setup_entry(hass, coordinator.entry, found.extend)
    for entity in found:
        entity.hass = hass
        entity.async_write_ha_state = MagicMock()
    return {
        f"{type(entity).__module__.rsplit('.', 1)[1]}:{entity.unique_id.removeprefix(f'{ADDRESS}_')}": entity
        for entity in found
    }


async def _wire(client: MagicMock, act: Callable[[], Awaitable[object]]) -> list[tuple[int, str]]:
    """The frames one action writes, with their time in milliseconds."""
    writes: list[tuple[int, str]] = []
    with virtual_clock() as clock:

        async def write(_char: object, data: bytes, *, response: bool) -> None:
            assert response is False
            writes.append((round(clock.now * 1000), bytes(data).hex()))

        client.write_gatt_char.side_effect = write
        await act()
    return writes


async def test_every_app_control_is_an_entity(
    hass, mock_coordinator_connected, mock_bleak_client,
):
    controller = await _bed(hass, mock_bleak_client)
    entities = await _entities(hass, controller)
    count = controller._coordinator.motor_pulse_count

    # V02 to V07: a long press clears, refreshes every 100 ms and releases three times.
    for axis, up, down in (
        ("back", "e5fe160000000105", "e5fe160000000204"),
        ("feet", "e5fe160000000402", "e5fe1600000008fe"),
        ("both", "e5fe1600000010f6", "e5fe1600000020e6"),
    ):
        entity = entities[f"cover:{axis}"]
        for move, frame in ((entity.async_open_cover, up), (entity.async_close_cover, down)):
            assert await _wire(mock_bleak_client, move) == [
                (0, STOP), *((100 * i, frame) for i in range(count)), *_release(100 * count - 100),
            ]
        assert await _wire(mock_bleak_client, entity.async_stop_cover) == FULL_STOP

    # V09 to V12 are single writes. Another preset is sent without a stop first.
    for key, frame in (
        ("preset_zero_g", "e5fe160100000104"), ("preset_flat", "e5fe160100000203"),
        ("preset_memory_1", "e5fe1601000008fd"), ("preset_memory_2", "e5fe1601000009fc"),
    ):
        assert await _wire(mock_bleak_client, entities[f"button:{key}"].async_press) == [(0, frame)]
    # V13: Stop ends a running preset with its own word.
    assert await _wire(mock_bleak_client, entities["button:stop"].async_press) == FULL_STOP

    # V14, V15 and V08 change stored positions, so an ordinary press sends nothing.
    for key, frames in (
        ("program_memory_1", [(0, "e5fe1620000008de")]),
        ("program_memory_2", [(0, "e5fe1620000009dd")]),
        ("cheers_remote_reset_memory",
         [(0, STOP), *((100 * i, RESET) for i in range(10)), *_release(900)]),
    ):
        entity = entities[f"button:{key}"]
        mock_bleak_client.write_gatt_char.reset_mock()
        with pytest.raises(ServiceValidationError):
            await entity.async_press()
        mock_bleak_client.write_gatt_char.assert_not_awaited()
        assert await _wire(
            mock_bleak_client, lambda entity=entity: entity.async_press_confirmed(True)
        ) == frames
    assert entities["button:cheers_remote_reset_memory"].entity_registry_enabled_default is False
    # This app cannot store Flat or Zero gravity.
    assert not {"button:ore_comfort_program_flat", "button:ore_comfort_program_zero_g"} & entities.keys()

    # V31 and V32.
    lamp = next(entity for key, entity in entities.items() if key.startswith("light:"))
    assert await _wire(mock_bleak_client, lamp.async_turn_on) == [(0, "e5fe1631000001d4")]
    assert await _wire(mock_bleak_client, lamp.async_turn_off) == [(0, "e5fe1631000000d5")]


async def test_massage_sends_the_timer_before_the_levels(
    hass, mock_coordinator_connected, mock_bleak_client, hass_storage,
):
    controller = await _bed(hass, mock_bleak_client)
    coordinator = controller._coordinator
    entities = await _entities(hass, controller)
    timer = entities["select:massage_timer"]
    # A fresh install starts with 10 minutes and every slider at zero.
    assert timer.current_option == "10 min"
    assert {coordinator.controller_state[key] for key in STATE_LEVEL.values()} == {0}
    start = entities["button:ore_comfort_massage_start"].async_press
    assert await _wire(mock_bleak_client, start) == [
        (0, TIMER[10]), (50, WAVE[0]), (100, HEAD[0]), (150, FOOT[0]),
    ]

    for minutes in (20, 30, 10, 20):
        assert await _wire(
            mock_bleak_client, lambda minutes=minutes: timer.async_select_option(f"{minutes} min")
        ) == [(0, TIMER[minutes])]
    for zone, frames in (("wave", WAVE), ("head", HEAD), ("foot", FOOT)):
        slider = entities[f"number:controller_number_ore_comfort_massage_{zone}"]
        for level in (0, 1, 2, 3):
            assert await _wire(
                mock_bleak_client, lambda s=slider, v=level: s.async_set_native_value(v)
            ) == [(0, TIMER[20]), (50, frames[level])]
    assert await _wire(mock_bleak_client, start) == [
        (0, TIMER[20]), (50, WAVE[3]), (100, HEAD[3]), (150, FOOT[3]),
    ]

    # Stop zeroes head and foot on the bed. The sliders and the timer keep their values.
    assert await _wire(mock_bleak_client, entities["button:massage_all_off"].async_press) == [
        (0, HEAD[0]), (50, FOOT[0]),
    ]
    assert coordinator.controller_state[STATE_TIMER] == 20
    await coordinator.async_shutdown()
    saved = {"wave": 3, "head": 3, "foot": 3, "timer": 20}
    assert hass_storage[f"{const.DOMAIN}.app_state_{ADDRESS.replace(':', '_').lower()}"]["data"] == {
        f"keeson:{APP}": saved
    }
    with pytest.raises(ValueError):
        controller.restore_persisted_app_state({**saved, "timer": 15})


async def test_stop_ends_a_hold_and_a_lost_link_gets_no_release(
    hass, mock_coordinator_connected, mock_bleak_client,
):
    controller = await _bed(hass, mock_bleak_client)
    coordinator = controller._coordinator
    cancel = coordinator.cancel_command

    async def stopped_hold() -> None:
        task = asyncio.create_task(controller.move_back_up())
        await asyncio.sleep(0.15)
        cancel.set()
        await task

    try:
        writes = await _wire(mock_bleak_client, stopped_hold)
    finally:
        cancel.clear()
    assert [frame for _, frame in writes] == [
        STOP, "e5fe160000000105", "e5fe160000000105", STOP, STOP, STOP,
    ]

    async def dropped_hold() -> None:
        task = asyncio.create_task(controller.move_back_up())
        await asyncio.sleep(0.05)
        controller.on_disconnect()
        with pytest.raises(BedNotConnectedError):
            await task

    assert await _wire(mock_bleak_client, dropped_hold) == [(0, STOP), (0, "e5fe160000000105")]


def _table(*services: tuple[str, list[tuple[str, list[str]]]]) -> list[SimpleNamespace]:
    return [
        SimpleNamespace(
            uuid=f"0000{service}-0000-1000-8000-00805f9b34fb",
            characteristics=[
                _char(f"0000{char}-0000-1000-8000-00805f9b34fb", modes) for char, modes in chars
            ],
        )
        for service, chars in services
    ]


@pytest.mark.parametrize(("table", "response"), [
    # The app needs neither FFE4 nor a unique FFE9 elsewhere in the table.
    (_table(("ffe5", [("ffe9", ["write"])]), ("abcd", [("ffe9", ["write-without-response"])])), True),
    (_table(("ffe5", [("ffe9", ["write", "write-without-response"])])), False),
    (_table(("abcd", [("ffe9", ["write"])])), None),
    (_table(("ffe5", [("ffe9", ["read"])])), None),
])
def test_the_writer_is_ffe9_under_ffe5(table, response):
    client = SimpleNamespace(address=ADDRESS, is_connected=True, services=table)
    if response is None:
        with pytest.raises(BedNotConnectedError):
            select_writer(client, ADDRESS)
    else:
        assert select_writer(client, ADDRESS) == (
            table[0].characteristics[0], response,
        )
    with pytest.raises(BedNotConnectedError):
        select_writer(client, "AA:BB:CC:DD:EE:01")


async def test_a_later_stop_covers_a_failed_one(
    hass, mock_coordinator_connected, mock_bleak_client,
):
    controller = await _bed(hass, mock_bleak_client)
    failing: set[int] = set()
    sent: list[str] = []

    async def write(_char: object, data: bytes, *, response: bool) -> None:
        sent.append(bytes(data).hex())
        if len(sent) in failing:
            raise BleakError("busy")

    mock_bleak_client.write_gatt_char.side_effect = write
    with virtual_clock():
        # Preset stop, then the three motor stops; only the last one arrives.
        failing.update((2, 3))
        await controller.stop_all()
        assert sent == [PRESET_STOP, STOP, STOP, STOP]
        sent.clear()
        failing.update((2, 3, 4))
        with pytest.raises(BleakError):
            await controller.stop_all()
        assert sent == [PRESET_STOP, STOP, STOP, STOP]
        # A lost preset stop is reported, and the motors still stop.
        sent.clear()
        failing.clear()
        failing.add(1)
        with pytest.raises(BleakError):
            await controller.stop_all()
        assert sent == [PRESET_STOP, STOP, STOP, STOP]


async def test_a_failed_stop_is_reported_when_the_link_then_drops(
    hass, mock_coordinator_connected, mock_bleak_client,
):
    controller = await _bed(hass, mock_bleak_client)
    sent: list[str] = []

    async def write(_char: object, data: bytes, *, response: bool) -> None:
        sent.append(bytes(data).hex())
        if sent[-1] == STOP and len(sent) > 1:
            controller.on_disconnect()
            raise BleakError("lost")

    mock_bleak_client.write_gatt_char.side_effect = write
    with virtual_clock(), pytest.raises(BleakError):
        await controller.move_back_up()
    # No stop reached the bed, so the hold must not look released.
    assert sent == [STOP, *["e5fe160000000105"] * controller._coordinator.motor_pulse_count, STOP]


@pytest.mark.parametrize("service", ["ffe5", "abcd"])
async def test_setup_by_app_name_checks_the_writer_and_asks_nothing(
    hass, monkeypatch, enable_custom_integrations, mock_bleak_client, service,
):
    """Setup and Reconfigure refuse a receiver without FFE9 under FFE5."""
    labels = {row["value"]: row["label"] for row in get_bed_type_options()}
    assert "芝华仕" in labels[f"keeson:{APP}"] and "CHEERS" in labels[f"keeson:{APP}"]
    flow = config_flow.AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    flow._app_after_device = "manual_entry"
    progress = AsyncMock(return_value={"type": "progress"})
    monkeypatch.setattr(flow, "async_step_setup_progress", progress)
    monkeypatch.setattr(flow, "_verification_possible", lambda: False)
    await flow.async_step_select_app()
    await flow.async_step_select_app({const.CONF_BED_TYPE: f"keeson:{APP}"})
    result = await flow.async_step_manual_entry({CONF_ADDRESS: ADDRESS})
    assert result.get("step_id") != "profile_questions"
    await finish_new_bed(flow, result)
    progress.assert_awaited_once()
    data = flow._pending_entry
    assert data[const.CONF_BED_TYPE] == const.BED_TYPE_KEESON
    assert data[const.CONF_PROTOCOL_VARIANT] == APP
    assert (data[const.CONF_MOTOR_COUNT], data[const.CONF_HAS_MASSAGE]) == (2, True)

    freshness, device = _fresh_gate("hci0", -55)
    device.address = mock_bleak_client.address = ADDRESS
    mock_bleak_client.services = _table((service, [("ffe9", ["write"])]))
    monkeypatch.setattr(
        config_flow, "async_wait_for_advertisement", AsyncMock(return_value=(freshness, device)),
    )
    establish = AsyncMock(return_value=mock_bleak_client)
    monkeypatch.setattr("bleak_retry_connector.establish_connection", establish)

    async def disconnect() -> None:
        mock_bleak_client.is_connected = False

    mock_bleak_client.disconnect.side_effect = disconnect
    flow._async_start_probe_operation()
    probe = await flow._async_probe_worker()
    valid = service == "ffe5"
    assert probe.outcome == (
        OperationOutcome.SUCCESS if valid else OperationOutcome.CONNECTION_FAILED
    )
    assert establish.await_args.kwargs["use_services_cache"] is False
    mock_bleak_client.write_gatt_char.assert_not_awaited()

    # Reconfigure runs the same check before it replaces the saved route.
    assert flow._migration_requires_check
    mock_bleak_client.is_connected = True
    if valid:
        flow._migration_endpoint_check(mock_bleak_client, data)
    else:
        with pytest.raises(BedNotConnectedError):
            flow._migration_endpoint_check(mock_bleak_client, data)
