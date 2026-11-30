"""Frozen Minamoto Bed 1.1.4 vectors and explicit HA route admission."""

import asyncio
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.exceptions import ServiceValidationError

from custom_components.adjustable_bed.bed_traits import bed_traits, default_connection_mode
from custom_components.adjustable_bed.beds.minamoto import MinamotoController
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.const import (
    CONF_BED_TYPE,
    CONF_PROTOCOL_VARIANT,
    DOMAIN,
    SIDE_BOTH,
)
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.position_estimate import PositionEstimates, async_measure_move
from custom_components.adjustable_bed.profiles import minamoto as app
from custom_components.adjustable_bed.services import async_register_services
from tests.form_helpers import NEW_BED_ROUTES, finish_new_bed, start_new_bed
from tests.test_controller_contract import _FactoryCoordinator
from tests.test_detection import _make_service_info
from tests.test_simmons import FFE0, FFE5, NUS, _service, make_controller

ROWS = {
    "stop": ("e6fe16000000000005", "05020000000000"),
    "tv": ("e6fe160040000000c5", "05020000400000"),
    "anti_snore": ("e6fe16008000000085", "05020000800000"),
    "zero_g": ("e6fe160010000000f5", "05020000100000"),
    "foot_down": ("e6fe160800000000fd", "05020000000800"),
    "foot_up": ("e6fe16040000000001", "05020000000400"),
    "head_down": ("e6fe16020000000003", "05020000000200"),
    "head_up": ("e6fe16010000000004", "05020000000100"),
    "flat": ("e6fe160000000800fd", "05020800000000"),
    "memory_2": ("e6fe16000004000001", "05020000200000"),
    "memory_1": ("e6fe16000001000004", "05020001000000"),
}


@pytest.mark.parametrize("action", ROWS)
@pytest.mark.parametrize(("route", "index"), [("p1", 0), ("p2", 1)])
def test_frozen_control_frames(action, route, index):
    assert app.control_frame(route, action).hex() == ROWS[action][index]


@pytest.mark.parametrize("origin", NEW_BED_ROUTES)
@pytest.mark.parametrize(("route", "label"), [("p1", "OKIN"), ("p2", "SmartBed")])
async def test_explicit_setup_route(hass, origin, route, label):
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    form = await flow.async_step_select_app()
    rows = form["data_schema"].schema[CONF_BED_TYPE].rows()
    info = _make_service_info(name="SmartBed123", service_uuids=[NUS[0]])
    flow._discovery_info = info
    flow._async_transport_note = AsyncMock(return_value="")
    result = await start_new_bed(flow, origin, rows[f"Minamoto Bed ({route.upper()} / {label})"])
    assert result["step_id"] == "finish_settings"
    flow._finish_with_verify = AsyncMock()
    await finish_new_bed(flow, result)
    saved = flow._finish_with_verify.await_args.args[0]
    assert saved[CONF_BED_TYPE] == "minamoto"
    assert saved[CONF_PROTOCOL_VARIANT] == route
    detected = detect_bed_type_detailed(info)
    assert "minamoto" not in {detected.bed_type, *(detected.ambiguous_types or ())}


@pytest.mark.parametrize("route", [None, "auto", "unknown"])
async def test_factory_rejects_unspecified_or_unknown_routes(route):
    with pytest.raises(ServiceValidationError, match="Choose the Minamoto Bed"):
        await create_controller(_FactoryCoordinator(), "minamoto", route, None)


@pytest.mark.parametrize(
    ("route", "index", "response", "services", "queries"),
    [
        ("p1", 0, True, [_service(*NUS)], ["e180039b"]),
        ("p2", 1, False, [_service(*FFE5), _service(*FFE0)], ["00c0", "00d0"]),
    ],
)
async def test_memory_button_and_diagnostic_query(route, index, response, services, queries):
    coordinator = make_controller(services=services)._coordinator
    controller = MinamotoController(coordinator, route)
    await controller.async_discover_capabilities()
    await controller.start_notify()
    write = coordinator.client.write_gatt_char
    write.assert_not_awaited()
    specs = {spec.key: spec for spec in controller.controller_button_specs}
    with patch("asyncio.sleep", new=AsyncMock()) as sleep:
        await specs["minamoto_memory_2"].press_fn(controller)
        assert [call.args[0] for call in sleep.await_args_list] == pytest.approx(
            (0.1, 0.4), abs=0.01
        )
        sleep.reset_mock()
        await specs["minamoto_refresh_alarms"].press_fn(controller)
        assert [call.args[0] for call in sleep.await_args_list] == ([] if response else [0.3])
    assert [call.args[1].hex() for call in write.await_args_list] == [
        ROWS["memory_2"][index],
        *([ROWS["stop"][index]] * 2),
        *queries,
    ]
    assert all(call.kwargs["response"] is response for call in write.await_args_list)
    assert controller.alarm_capability is None
    assert not controller.supports_clock_sync and not controller.supports_memory_programming


async def test_release_and_latched_notifications_stay_on_the_original_link():
    coordinator = make_controller()._coordinator
    controller = MinamotoController(coordinator, "p1")
    await controller.async_discover_capabilities()
    await controller.start_notify()
    first = coordinator.client
    stale_notify = first.start_notify.await_args.args[1]
    stale_notify(None, bytearray.fromhex("a50c01"))
    stale_notify(None, bytearray.fromhex("e6fe16" + "00" * 17))
    stale_notify(None, bytearray.fromhex("ed8003"))
    assert [row[0] for row in controller._notifications] == [
        "p2_alarm_candidate",
        "latch",
        "unresolved_continuation",
    ]

    second = make_controller().client

    async def reconnect(_delay):
        if coordinator.client is first:
            coordinator.client = second
            await controller.async_discover_capabilities()
            await controller.start_notify()

    with (
        patch("asyncio.sleep", side_effect=reconnect),
        pytest.raises(BedNotConnectedError),
    ):
        await controller.move_head_up()
    assert [call.args[1].hex() for call in first.write_gatt_char.await_args_list] == [
        ROWS["head_up"][0]
    ]
    second.write_gatt_char.assert_not_awaited()
    stale_notify(None, bytearray.fromhex("ed8003"))
    assert controller.protocol_diagnostics["alarm_notifications"] == []


async def test_cancelled_movement_attempts_both_stop_writes():
    coordinator = make_controller()._coordinator
    controller = MinamotoController(coordinator, "p1")
    await controller.async_discover_capabilities()

    async def cancel_after_first_write(_characteristic, frame, **_kwargs):
        if frame.hex() == ROWS["head_up"][0]:
            coordinator.cancel_command.set()
            movement.cancel()

    coordinator.client.write_gatt_char.side_effect = cancel_after_first_write
    with patch("asyncio.sleep", new=AsyncMock()):
        movement = asyncio.create_task(controller.move_head_up())
        with pytest.raises(asyncio.CancelledError):
            await movement
    assert [call.args[1].hex() for call in coordinator.client.write_gatt_char.await_args_list] == [
        ROWS["head_up"][0],
        ROWS["stop"][0],
        ROWS["stop"][0],
    ]


@pytest.mark.parametrize("stall_press", [True, False])
async def test_stalled_write_times_out_and_still_attempts_remaining_stop(stall_press):
    coordinator = make_controller()._coordinator
    controller = MinamotoController(coordinator, "p1")
    await controller.async_discover_capabilities()
    write = coordinator.client.write_gatt_char

    async def stall_first_write(*_args, **_kwargs):
        if write.await_count == 1:
            await asyncio.Event().wait()

    write.side_effect = stall_first_write
    with (
        patch("custom_components.adjustable_bed.beds.minamoto.WRITE_TIMEOUT", 0.01),
        patch("asyncio.sleep", new=AsyncMock()),
        pytest.raises(TimeoutError),
    ):
        async with asyncio.timeout(1):
            if stall_press:
                await controller.move_head_up()
            else:
                await controller.stop_all()
    expected = [ROWS["head_up"][0]] if stall_press else []
    assert [call.args[1].hex() for call in write.await_args_list] == expected + [ROWS["stop"][0]] * 2


@pytest.mark.parametrize("press_fails", [False, True])
async def test_lost_session_reports_stop_failure_without_touching_successor(press_fails):
    coordinator = make_controller()._coordinator
    controller = MinamotoController(coordinator, "p1")
    await controller.async_discover_capabilities()
    first = coordinator.client
    successor = make_controller().client
    failure = RuntimeError("press failed")
    first.write_gatt_char.side_effect = failure

    async def reconnect(_delay):
        if coordinator.client is first:
            coordinator.client = successor
            await controller.async_discover_capabilities()

    with patch("asyncio.sleep", side_effect=reconnect):
        if press_fails:
            with pytest.raises(RuntimeError) as exc:
                await controller.move_head_up()
            assert exc.value is failure
            first.write_gatt_char.assert_awaited_once()
        else:
            with pytest.raises(BedNotConnectedError):
                await controller.stop_all()
            first.write_gatt_char.assert_not_awaited()
    successor.write_gatt_char.assert_not_awaited()


async def test_resubscribe_on_retained_link_ignores_previous_callback():
    coordinator = make_controller()._coordinator
    controller = MinamotoController(coordinator, "p1")
    await controller.async_discover_capabilities()
    await controller.start_notify()
    first = coordinator.client.start_notify.await_args.args[1]
    first(None, bytearray.fromhex("e6fe16" + "00" * 17))
    await controller.stop_notify()
    coordinator.client.stop_notify.assert_awaited_once()
    await controller.start_notify()
    second = coordinator.client.start_notify.await_args.args[1]
    first(None, bytearray.fromhex("a50c01"))
    second(None, bytearray.fromhex("ed8003"))
    assert controller.protocol_diagnostics["alarm_notifications"] == [
        ("p1_alarm_candidate", "ed8003"),
    ]
    await controller.refresh_alarms()
    coordinator.client.write_gatt_char.assert_awaited_once()


@pytest.mark.parametrize("calibration", [False, True])
async def test_duration_rejected_before_any_motion(hass, calibration):
    coordinator = make_controller()._coordinator
    coordinator.is_connected = False
    coordinator.bed_type = "minamoto"
    controller = MinamotoController(coordinator, "p1")
    coordinator.capability_controller = controller
    await async_register_services(hass)

    with (
        patch(
            "custom_components.adjustable_bed.services._resolve_sided_targets",
            return_value=([(coordinator, SIDE_BOTH)], []),
        ),
        patch(
            "custom_components.adjustable_bed.services._validation_controller",
            new=AsyncMock(return_value=controller),
        ),
        pytest.raises(ServiceValidationError, match="specified duration"),
    ):
        if calibration:
            with patch(
                "custom_components.adjustable_bed.position_estimate._parent",
                return_value=coordinator,
            ):
                manager = PositionEstimates(hass, "minamoto", [(coordinator.address, None)])
                await async_measure_move(
                    hass, manager, manager.beds[coordinator.address], "back", "up"
                )
        else:
            await hass.services.async_call(
                DOMAIN,
                "timed_move",
                {"device_id": ["bed"], "motor": "back", "direction": "up", "duration_ms": 500},
                blocking=True,
            )
    coordinator.client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("route", ["p1", "p2"])
def test_alarm_diagnostics_default_to_idle_retention(route):
    traits = bed_traits("minamoto", route)
    assert traits.connection_scoped_state
    assert default_connection_mode("minamoto", route) == "idle"
