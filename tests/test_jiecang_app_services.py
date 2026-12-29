"""Service validation and serialized dispatch for the Jiecang app controllers."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import voluptuous as vol
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError

from custom_components.adjustable_bed.alarm import AlarmCapability
from custom_components.adjustable_bed.beds.jiecang.app import JiecangAppController
from custom_components.adjustable_bed.beds.jiecang.app_services import (
    SERVICE_JIECANG_STOP_WAKE,
    SERVICE_JIECANG_WAKE,
)
from custom_components.adjustable_bed.const import (
    BED_TYPE_JIECANG_APP,
    DOMAIN,
    SIDE_BOTH,
    SIDE_RIGHT,
)
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.paired_coordinator import PairedBedCoordinator
from custom_components.adjustable_bed.services import (
    SERVICE_RENAME,
    SERVICE_SET_ALARM,
    async_register_services,
)
from tests.alarm_helpers import use_shared_alarm_writer
from tests.error_helpers import raises_key


@pytest.fixture
async def service_target(hass: HomeAssistant):
    """Use real registered schemas and dispatch with a client-free controller."""
    await async_register_services(hass)
    controller = MagicMock(
        spec=JiecangAppController,
        supports_clock_alarm=True,
        supports_preset_yoga=True,
        supports_wake_routine=True,
        supports_device_rename=True,
        device_rename_needs_live_validation=False,
        disconnects_after_rename=False,
        validate_device_rename=MagicMock(),
        configure_clock_alarm=AsyncMock(),
        execute_wake_routine=AsyncMock(),
        stop_wake_routine=AsyncMock(),
        rename_device=AsyncMock(),
    )
    use_shared_alarm_writer(
        controller,
        AlarmCapability(
            wake_actions=("flat", "zero_g", "anti_snore", "memory_1", "memory_2", "yoga"),
            weekdays=True,
            massage_levels=3,
        ),
    )
    coordinator = MagicMock(spec=AdjustableBedCoordinator)
    coordinator.name = "Jiecang bed"
    coordinator.bed_type = BED_TYPE_JIECANG_APP
    coordinator.controller_side = None
    coordinator.capability_controller = controller

    async def execute(command, *args, **kwargs):
        await command(controller)

    coordinator.async_execute_controller_command = AsyncMock(side_effect=execute)
    coordinator.async_stop_motor = AsyncMock(side_effect=execute)
    with (
        patch(
            "custom_components.adjustable_bed.services._resolve_sided_targets",
            return_value=([(coordinator, SIDE_BOTH)], []),
        ) as resolve,
        patch("custom_components.adjustable_bed.services._resolve_sided_targets", new=resolve),
    ):
        yield coordinator, controller, resolve


async def test_alarm_converts_weekdays_and_time_without_interrupting_motion(
    hass: HomeAssistant, service_target
):
    coordinator, controller, _ = service_target
    await hass.services.async_call(
        DOMAIN,
        SERVICE_SET_ALARM,
            {
            "device_id": "bed",
            "enabled": True,
            "time": "07:35:00",
            "weekdays": ["monday", "friday", "sunday"],
            "wake_action": "yoga",
            "head_massage_level": 3,
            "foot_massage_level": 2,
        },
        blocking=True,
    )
    controller.configure_clock_alarm.assert_awaited_once_with(
        enabled=True,
        weekdays=(0, 4, 6),
        hour=7,
        minute=35,
        preset="yoga",
        head_level=3,
        foot_level=2,
    )
    kwargs = coordinator.async_execute_controller_command.await_args.kwargs
    assert kwargs["cancel_running"] is False
    assert kwargs["resource"] == "configuration"


async def test_alarm_can_be_disabled_with_default_fields(hass: HomeAssistant, service_target):
    _, controller, _ = service_target
    await hass.services.async_call(
        DOMAIN,
        SERVICE_SET_ALARM,
            {"device_id": "bed", "enabled": False},
        blocking=True,
    )
    controller.configure_clock_alarm.assert_awaited_once_with(
        enabled=False,
        weekdays=(),
        hour=0,
        minute=0,
        preset="flat",
        head_level=0,
        foot_level=0,
    )


async def test_yoga_alarm_validates_every_target_before_writing(
    hass: HomeAssistant, service_target
):
    coordinator, controller, resolve = service_target
    unsupported = MagicMock(spec=AdjustableBedCoordinator)
    unsupported.name = "Controller without Yoga"
    unsupported.bed_type = BED_TYPE_JIECANG_APP
    unsupported.controller_side = None
    unsupported.capability_controller = MagicMock(
        spec=JiecangAppController,
        supports_clock_alarm=True,
        supports_preset_yoga=False,
        alarm_capability=AlarmCapability(
            wake_actions=("flat", "zero_g", "anti_snore", "memory_1", "memory_2"),
            weekdays=True,
            massage_levels=3,
        ),
    )
    resolve.return_value = ([(coordinator, SIDE_BOTH), (unsupported, SIDE_BOTH)], [])
    with raises_key("alarm_wake_action_not_supported", ServiceValidationError):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_SET_ALARM,
                    {
                "device_id": ["bed", "other"],
                "enabled": True,
                "time": "07:00:00",
                "wake_action": "yoga",
            },
            blocking=True,
        )
    controller.configure_clock_alarm.assert_not_awaited()
    coordinator.async_execute_controller_command.assert_not_awaited()
    unsupported.async_execute_controller_command.assert_not_called()


async def test_wake_uses_coordinator_cancellation(hass: HomeAssistant, service_target):
    coordinator, controller, _ = service_target
    await hass.services.async_call(
        DOMAIN,
        SERVICE_JIECANG_WAKE,
        {
            "device_id": "bed",
            "preset": "memory_2",
            "head_level": 1,
            "foot_level": 2,
        },
        blocking=True,
    )
    controller.execute_wake_routine.assert_awaited_once_with(
        preset="memory_2", head_level=1, foot_level=2
    )
    assert coordinator.async_execute_controller_command.await_args.kwargs["cancel_running"]
    assert coordinator.async_execute_controller_command.await_args.kwargs["expected_stop_epoch"] == coordinator.stop_epoch


async def test_rename_is_serialized_as_configuration(hass: HomeAssistant, service_target):
    coordinator, controller, _ = service_target
    await hass.services.async_call(
        DOMAIN,
        SERVICE_RENAME,
        {"device_id": "bed", "name": "MyBed"},
        blocking=True,
    )
    controller.rename_device.assert_awaited_once_with("MyBed")
    kwargs = coordinator.async_execute_controller_command.await_args.kwargs
    assert kwargs["cancel_running"] is False
    assert kwargs["resource"] == "configuration"


@pytest.mark.parametrize(
    ("service", "data", "capability"),
    [
        (SERVICE_SET_ALARM, {"enabled": True, "time": "07:00:00"}, "alarm_capability"),
        (SERVICE_JIECANG_WAKE, {}, "supports_wake_routine"),
        (SERVICE_JIECANG_STOP_WAKE, {}, "supports_wake_routine"),
        (SERVICE_RENAME, {"name": "Bed"}, "supports_device_rename"),
    ],
)
async def test_all_targets_are_validated_before_writing(
    hass: HomeAssistant, service_target, service, data, capability
):
    coordinator, _, resolve = service_target
    unsupported = MagicMock(spec=AdjustableBedCoordinator)
    unsupported.name = "Unsupported bed"
    unsupported.bed_type = BED_TYPE_JIECANG_APP
    unsupported.controller_side = None
    unsupported.capability_controller = MagicMock(
        spec=JiecangAppController,
        device_rename_needs_live_validation=False,
        **{capability: None if capability == "alarm_capability" else False},
    )
    resolve.return_value = ([(coordinator, SIDE_BOTH), (unsupported, SIDE_BOTH)], [])
    with raises_key({"feature_not_supported", "alarm_not_supported", "device_rename_not_supported"}, ServiceValidationError):
        await hass.services.async_call(
            DOMAIN, service, {"device_id": ["bed", "other"], **data}, blocking=True
        )
    coordinator.async_execute_controller_command.assert_not_awaited()
    unsupported.async_execute_controller_command.assert_not_called()


@pytest.mark.parametrize(
    ("service", "data"),
    [
        (SERVICE_SET_ALARM, {"enabled": True, "weekdays": ["holiday"]}),
        (SERVICE_SET_ALARM, {"enabled": True, "time": "25:00:00"}),
        (SERVICE_JIECANG_WAKE, {"preset": "tv"}),
        (SERVICE_JIECANG_WAKE, {"right_level": -1}),
        (SERVICE_JIECANG_WAKE, {"head_level": 4}),
        (SERVICE_JIECANG_WAKE, {"device_id": []}),
    ],
)
async def test_invalid_fields_do_not_dispatch(hass: HomeAssistant, service_target, service, data):
    coordinator, _, resolve = service_target
    with pytest.raises(vol.Invalid):
        await hass.services.async_call(DOMAIN, service, {"device_id": "bed", **data}, blocking=True)
    resolve.assert_not_called()
    coordinator.async_execute_controller_command.assert_not_awaited()


async def test_wake_preserves_paired_side_dispatch(hass: HomeAssistant, service_target):
    coordinator, controller, resolve = service_target
    pair = MagicMock(spec=PairedBedCoordinator)
    pair.child_for_side.return_value = coordinator

    async def execute(command, **kwargs):
        await command(controller)

    pair.async_execute_controller_command = AsyncMock(side_effect=execute)
    resolve.return_value = ([(pair, SIDE_RIGHT)], [])
    await hass.services.async_call(
        DOMAIN,
        SERVICE_JIECANG_WAKE,
        {"device_id": "pair", "side": SIDE_RIGHT},
        blocking=True,
    )
    kwargs = pair.async_execute_controller_command.await_args.kwargs
    assert kwargs["side"] == SIDE_RIGHT
    assert kwargs["cancel_running"] is True
    controller.execute_wake_routine.assert_awaited_once_with(
        preset="flat", head_level=0, foot_level=0
    )
    coordinator.async_execute_controller_command.assert_not_awaited()


async def test_stop_wake_interrupts_through_coordinator(hass: HomeAssistant, service_target):
    coordinator, controller, _ = service_target
    await hass.services.async_call(
        DOMAIN, SERVICE_JIECANG_STOP_WAKE, {"device_id": "bed"}, blocking=True
    )
    controller.stop_wake_routine.assert_awaited_once_with()
    assert coordinator.async_stop_motor.await_args.args[1] == "*"
    controller.configure_clock_alarm.assert_not_awaited()


async def test_missing_device_prevents_partial_dispatch(hass: HomeAssistant, service_target):
    coordinator, _, resolve = service_target
    resolve.return_value = ([(coordinator, SIDE_BOTH)], ["missing"])
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_JIECANG_WAKE,
            {"device_id": ["bed", "missing"]},
            blocking=True,
        )
    coordinator.async_execute_controller_command.assert_not_awaited()
