"""Frozen Minamoto Bed 1.1.4 vectors and explicit HA route admission."""

import asyncio
from dataclasses import replace
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import ANY, AsyncMock, MagicMock, patch

import pytest
from homeassistant.exceptions import ServiceValidationError

from custom_components.adjustable_bed.bed_traits import bed_traits, default_connection_mode
from custom_components.adjustable_bed.beds.minamoto import MinamotoController
from custom_components.adjustable_bed.button import PairedBedCombinedMotorButton
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.const import (
    CONF_BED_TYPE,
    CONF_PROTOCOL_VARIANT,
    DOMAIN,
    SIDE_BOTH,
    SIDE_LEFT,
    SIDE_RIGHT,
)
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.position_estimate import PositionEstimates, async_measure_move
from custom_components.adjustable_bed.profiles import minamoto as app
from custom_components.adjustable_bed.services import async_register_services
from tests.form_helpers import NEW_BED_ROUTES, finish_new_bed, start_new_bed
from tests.hold_lease_wire import virtual_clock
from tests.test_controller_contract import _FactoryCoordinator
from tests.test_detection import _make_service_info
from tests.test_simmons import FFE0, FFE5, NUS, _service
from tests.test_simmons import make_controller as make_simmons_controller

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


def make_controller(services=None):
    controller = make_simmons_controller(services=services)
    for service in controller.client.services:
        for characteristic in service.characteristics:
            characteristic.properties = ["write", "write-without-response", "notify"]
    return controller


@pytest.mark.parametrize("action", ROWS)
@pytest.mark.parametrize(("route", "index"), [("p1", 0), ("p2", 1)])
def test_frozen_control_frames(action, route, index):
    assert app.control_frame(route, action).hex() == ROWS[action][index]


@pytest.mark.parametrize("origin", NEW_BED_ROUTES)
@pytest.mark.parametrize(
    ("route", "label", "name"),
    [("p1", "OKIN", "sMaRtBeD123"), ("p2", "SmartBed", "oKiN123")],
)
async def test_explicit_setup_route(hass, origin, route, label, name):
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    form = await flow.async_step_select_app()
    rows = form["data_schema"].schema[CONF_BED_TYPE].rows()
    info = _make_service_info(name=name, service_uuids=[NUS[0]])
    flow._discovery_info = info
    flow._async_transport_note = AsyncMock(return_value="")
    result = await start_new_bed(flow, origin, rows[f"Minamoto Bed app (name starts with {label})"])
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
    assert controller.alarm_capability.slots == 2
    assert controller.supports_memory_programming


@pytest.mark.parametrize(("route", "index"), [("p1", 0), ("p2", 1)])
@pytest.mark.parametrize("slot", [1, 2])
async def test_memory_programming_holds_the_same_key_for_five_seconds(route, index, slot):
    coordinator = make_controller()._coordinator
    controller = MinamotoController(coordinator, route)
    await controller.async_discover_capabilities()
    await controller.start_notify()
    with virtual_clock():
        await controller.program_memory(slot)
    writes = [call.args[1].hex() for call in coordinator.client.write_gatt_char.await_args_list]
    assert writes == [*[ROWS[f"memory_{slot}"][index]] * 17, *[ROWS["stop"][index]] * 2]


@pytest.mark.parametrize(
    ("route", "when", "expected"),
    [
        ("p1", "2026-12-01T07:45:58", "e780017e0b01072d3a9f"),
        ("p2", "2026-12-01T07:45:58", "07041a0c0102072d3a"),
        ("p1", "2025-01-26T13:06:07", "e780017d001a0d0607e6"),
        ("p2", "2025-01-26T13:06:07", "070419011a070d0607"),
    ],
)
async def test_clock_sync_uses_the_selected_route_and_local_time(route, when, expected):
    coordinator = make_controller()._coordinator
    controller = MinamotoController(coordinator, route)
    await controller.async_discover_capabilities()
    with patch("homeassistant.util.dt.now", return_value=datetime.fromisoformat(when)):
        await controller.sync_clock()
    write = coordinator.client.write_gatt_char
    write.assert_awaited_once_with(
        coordinator.client.services[0].characteristics[0],
        bytes.fromhex(expected),
        response=route == "p1",
    )
    assert controller.supports_clock_sync


@pytest.mark.parametrize(
    ("route", "write_props", "notify_props"),
    [
        ("p1", ["write-without-response"], ["notify"]),
        ("p2", ["write"], ["indicate"]),
        ("p2", ["write-without-response"], ["read"]),
    ],
)
async def test_selected_roles_must_support_the_route(route, write_props, notify_props):
    coordinator = make_controller(services=[_service(*NUS), _service(*FFE5)])._coordinator
    # Last matching write wins even when the earlier UART write has both properties.
    coordinator.client.services[1].characteristics[0].properties = write_props
    coordinator.client.services[0].characteristics[1].properties = notify_props
    controller = MinamotoController(coordinator, route)
    with pytest.raises(BedNotConnectedError):
        await controller.async_discover_capabilities()
    coordinator.client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("route", ["p1", "p2"])
async def test_indication_and_write_roles_are_selected_independently(route):
    coordinator = make_controller(services=[_service(*NUS), _service(*FFE0)])._coordinator
    indication = coordinator.client.services[1].characteristics[0]
    indication.properties = ["indicate"]
    controller = MinamotoController(coordinator, route)
    await controller.async_discover_capabilities()
    await controller.start_notify()
    assert coordinator.client.start_notify.await_args.args[0] is indication
    assert controller.control_characteristic_uuid.lower() == NUS[1]


@pytest.mark.parametrize("header", ["a50c", "a50d"])
@pytest.mark.parametrize("length", [10, 15])
async def test_p2_readback_decodes_the_observer_fields_and_suppresses_continuation(header, length):
    coordinator = make_controller()._coordinator
    controller = MinamotoController(coordinator, "p2")
    await controller.async_discover_capabilities()
    await controller.start_notify()
    receive = coordinator.client.start_notify.await_args.args[1]
    valid = bytearray.fromhex(header + "0eff3e05072dff01") + bytearray(length - 10)
    wrong_byte = valid.copy()
    wrong_byte[2] = 0
    fragment = bytearray.fromhex("e6fe16" + "00" * 17)
    for raw in (wrong_byte, valid[:9], fragment, b"\0\0", valid):
        receive(None, raw)
        assert controller.protocol_diagnostics["alarm_reports"] == []
    notifications = controller.protocol_diagnostics["alarm_notifications"]
    assert isinstance(notifications, list)
    assert notifications[-1] == ("unresolved_continuation", valid.hex())

    slot = 1 if header == "a50c" else 2
    expected = {"slot": slot, "hour": 7, "minute": 45, "weekdays": 62, "mode": 5}
    receive(None, valid)
    assert controller.protocol_diagnostics["alarm_reports"] == [{**expected, "enabled": True}]
    valid[9] = 0
    receive(None, valid)
    assert controller.protocol_diagnostics["alarm_reports"] == [{**expected, "enabled": False}]
    valid[9] = 1
    valid[4:8] = bytes(4)
    empty = {"slot": slot, "hour": 0, "minute": 0, "weekdays": 0, "mode": 0}
    receive(None, valid)
    assert controller.protocol_diagnostics["alarm_reports"] == [{**empty, "enabled": False}]
    valid[9] = 2
    receive(None, valid)
    assert controller.protocol_diagnostics["alarm_reports"] == [{**empty, "enabled": True}]
    await controller.stop_notify()
    assert controller.protocol_diagnostics["alarm_reports"] == []


def test_p1_readback_requires_both_slots_and_uses_the_weekday_enable_sentinel():
    data = bytes.fromhex("ed8003072dbe1116058013")
    assert app.alarm_reports("p1", data[:10]) == ()
    assert app.alarm_reports("p2", data) == ()
    assert app.alarm_reports("p1", data) == app.alarm_reports("p1", data + b"\xff") == (
        app.AlarmReport(1, 7, 45, 190, 17, True),
        app.AlarmReport(2, 22, 5, 128, 19, False),
    )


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


@pytest.mark.parametrize(("route", "index"), [("p1", 0), ("p2", 1)])
async def test_cancelled_hold_does_not_refresh_and_releases_both_axes(route, index):
    coordinator = make_controller()._coordinator
    controller = MinamotoController(coordinator, route)
    await controller.async_discover_capabilities()

    async def cancel_after_first_write(_characteristic, _frame, **_kwargs):
        coordinator.cancel_command.set()

    write = coordinator.client.write_gatt_char
    write.side_effect = cancel_after_first_write
    with patch("asyncio.sleep", new=AsyncMock()):
        await controller.hold_control("head_up", 1000)
    assert [call.args[1].hex() for call in write.await_args_list] == [
        ROWS["head_up"][index],
        ROWS["stop"][index],
        ROWS["stop"][index],
    ]
    assert controller.execution.hold_for("head_up") == "stream"
    assert controller.execution.hold_for("memory_1") is None


@pytest.mark.parametrize("caller_cancelled", [False, True])
async def test_ended_hold_never_writes_after_waiting_for_gatt(monkeypatch, caller_cancelled):
    coordinator = make_controller()._coordinator
    controller = MinamotoController(coordinator, "p1")
    await controller.async_discover_capabilities()
    cancelled = False
    context = SimpleNamespace(
        hold_deadline=None, cancellation_started_at=None,
        caller_is_cancelling=lambda: cancelled,
    )
    monkeypatch.setattr(
        "custom_components.adjustable_bed.beds.minamoto.current_command_context", lambda: context,
    )
    with virtual_clock():
        async with controller._ble_lock:
            duration = 1000 if caller_cancelled else 100
            movement = asyncio.create_task(controller.hold_control("head_up", duration))
            await asyncio.sleep(0.120)
            cancelled = caller_cancelled
        await movement
    coordinator.client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("mode", ["concurrent", "sequential"])
async def test_both_button_taps_without_requiring_timed_movement(mode):
    controller = MinamotoController(make_controller()._coordinator, "p1")
    spec = next(control for control in controller.motor_control_specs if control.key == "back")
    spec = replace(spec, open_fn=AsyncMock())
    coordinator = MagicMock(
        pair_id="pair", device_info={}, connection_mode=mode,
        async_execute_controller_command=AsyncMock(),
    )
    coordinator.children = {
        side: SimpleNamespace(capability_controller=controller, controller_side=None, bed_type="minamoto")
        for side in (SIDE_LEFT, SIDE_RIGHT)
    }
    button = PairedBedCombinedMotorButton(coordinator, spec, "up")
    attributes = button.extra_state_attributes
    if mode == "concurrent":
        assert attributes["held_control"] == "head_up"
        assert attributes["hold_lease_mode"] == "stream"
        assert attributes["timed_move"] is False
    else:
        assert "held_control" not in attributes
    await button.async_press()
    execute = coordinator.async_execute_controller_command
    execute.assert_awaited_once_with(ANY, side=SIDE_BOTH, cancel_running=True, resource="*")
    await execute.await_args.args[0](controller)
    spec.open_fn.assert_awaited_once_with(controller)


@pytest.mark.parametrize("cancel_task", [False, True])
async def test_hold_release_offsets_are_anchored_to_when_motion_ends(cancel_task):
    coordinator = make_controller()._coordinator
    controller = MinamotoController(coordinator, "p1")
    await controller.async_discover_capabilities()
    frames = []

    async def write(_characteristic, frame, **_kwargs):
        frames.append((round(asyncio.get_running_loop().time() * 1000), frame.hex()))
        if frame.hex() == ROWS["head_up"][0]:
            await asyncio.sleep(0.09)

    coordinator.client.write_gatt_char.side_effect = write
    with virtual_clock():
        if cancel_task:
            movement = asyncio.create_task(controller.hold_control("head_up", 1000))
            await asyncio.sleep(0.020)
            movement.cancel()
            with pytest.raises(asyncio.CancelledError):
                await movement
        else:
            await controller.hold_control("head_up", 20)
    assert frames == [
        (0, ROWS["head_up"][0]), (120, ROWS["stop"][0]), (420, ROWS["stop"][0]),
    ]


async def test_renewed_lease_does_not_move_the_refresh_deadline(monkeypatch):
    coordinator = make_controller()._coordinator
    controller = MinamotoController(coordinator, "p1")
    await controller.async_discover_capabilities()
    context = SimpleNamespace(
        hold_deadline=0.1, cancellation_started_at=None, caller_is_cancelling=None,
    )
    monkeypatch.setattr(
        "custom_components.adjustable_bed.beds.minamoto.current_command_context", lambda: context,
    )
    movement_times = []

    async def write(_characteristic, frame, **_kwargs):
        if frame.hex() == ROWS["head_up"][0]:
            movement_times.append(round(asyncio.get_running_loop().time() * 1000))

    coordinator.client.write_gatt_char.side_effect = write
    with virtual_clock():
        movement = asyncio.create_task(controller.hold_control("head_up", 1000))
        await asyncio.sleep(0.08)
        context.hold_deadline = 0.43
        await movement
    assert movement_times == [0, 300]


@pytest.mark.parametrize("route", ["press", "hold", "stop"])
async def test_stalled_write_times_out_and_still_attempts_remaining_stop(route):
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
            if route == "press":
                await controller.move_head_up()
            elif route == "hold":
                await controller.hold_control("head_up", 1)
            else:
                await controller.stop_all()
    expected = [] if route == "stop" else [ROWS["head_up"][0]]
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
