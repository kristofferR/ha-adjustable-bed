"""Richmat MH alarm and aroma actions validate every target before writing."""

from __future__ import annotations

import asyncio
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import yaml
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError

from custom_components.adjustable_bed.alarm import AlarmCapability
from custom_components.adjustable_bed.beds.richmat_mh.controller import RichmatMhController
from custom_components.adjustable_bed.beds.richmat_mh.services import (
    SERVICE_RICHMAT_MH_AROMA,
    SERVICE_RICHMAT_MH_LIGHT_COLOR,
)
from custom_components.adjustable_bed.const import BED_TYPE_RICHMAT_REVIVE, DOMAIN, SIDE_BOTH
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.services import async_register_services

ROOT = Path(__file__).parents[1] / "custom_components" / "adjustable_bed"


def _target(name: str = "Bed") -> tuple[MagicMock, SimpleNamespace]:
    controller = MagicMock(
        spec=RichmatMhController,
        supports_richmat_mh_alarm=True,
        supports_richmat_mh_aroma=True,
        supports_richmat_mh_waist_alarm=True,
        supports_richmat_mh_light_color=True,
        set_light_color=AsyncMock(),
        richmat_mh_waist_alarm=AsyncMock(),
        validate_richmat_mh_alarm=MagicMock(),
        richmat_mh_alarm=AsyncMock(),
        richmat_mh_aroma=AsyncMock(),
        alarm_capability=AlarmCapability(
            wake_actions=("none", "tv"),
            massage=True,
            massage_zones=("head",),
            weekdays=True,
            massage_intensities=3,
            mattress_sides=("left", "right", "both"),
        ),
    )
    # The controller's own request mapping, on a mock bed.
    controller._multi_alarm = MagicMock(return_value=False)
    controller._waist_repeat = RichmatMhController._waist_repeat
    controller._alarm_positions = RichmatMhController._alarm_positions
    controller.richmat_mh_alarm_massages = ("head_massage",)
    for name in ("_alarm_fields", "_massage_options", "validate_alarm", "configure_alarm"):
        setattr(
            controller,
            name,
            getattr(RichmatMhController, name).__get__(controller),
        )
    coordinator = MagicMock(spec=AdjustableBedCoordinator)
    coordinator.name = name
    coordinator.bed_type = BED_TYPE_RICHMAT_REVIVE
    coordinator.controller_side = None
    coordinator.capability_controller = controller

    async def execute(command, **kwargs):
        await command(controller)

    coordinator.async_execute_controller_command = AsyncMock(side_effect=execute)
    return coordinator, controller


@pytest.fixture
async def targets(hass: HomeAssistant):
    await async_register_services(hass)
    first, second = _target("First"), _target("Second")
    with patch(
        "custom_components.adjustable_bed.services._resolve_sided_targets",
        return_value=([(first[0], SIDE_BOTH), (second[0], SIDE_BOTH)], []),
    ):
        yield first, second


async def test_alarm_sends_the_countdown_from_local_time(hass, targets) -> None:
    (coordinator, controller), _ = targets
    now = datetime(2026, 10, 2, 22, 30)
    with patch("custom_components.adjustable_bed.beds.richmat_mh.controller.dt_util.now", return_value=now):
        await hass.services.async_call(DOMAIN, "set_alarm", {
            "device_id": "bed", "enabled": True, "time": "06:45:00",
            "wake_action": "tv", "massage": True, "massage_zone": "head",
        }, blocking=True)
    controller.richmat_mh_alarm.assert_awaited_once_with(
        enabled=True, minutes=495, position="tv", massage=("head_massage",), slot=None
    )
    kwargs = coordinator.async_execute_controller_command.await_args.kwargs
    assert kwargs["cancel_running"] is False and kwargs["resource"] == "configuration"


async def test_alarm_is_validated_on_every_target_before_any_write(hass, targets) -> None:
    (first, first_ctrl), (second, second_ctrl) = targets
    second_ctrl.validate_richmat_mh_alarm.side_effect = ValueError("not on this model")
    with pytest.raises(ServiceValidationError, match="not on this model"):
        await hass.services.async_call(DOMAIN, "set_alarm", {
            "device_id": ["a", "b"], "enabled": False,
        }, blocking=True)
    first_ctrl.validate_richmat_mh_alarm.assert_called_once_with(
        enabled=False, position=None, massage=(), slot=None
    )
    first.async_execute_controller_command.assert_not_awaited()
    second.async_execute_controller_command.assert_not_awaited()


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ({"enabled": True}, "Choose an alarm time"),
        ({"enabled": True, "time": "06:45:30", "wake_action": "tv"}, "whole minutes"),
        ({"enabled": True, "time": "06:45:00", "weekdays": ["monday"]}, "runs once"),
    ],
)
async def test_alarm_time_rules(hass, targets, data, message) -> None:
    (coordinator, _), _ = targets
    with pytest.raises(ServiceValidationError, match=message):
        await hass.services.async_call(
            DOMAIN, "set_alarm", {"device_id": "bed", **data}, blocking=True
        )
    coordinator.async_execute_controller_command.assert_not_awaited()


async def test_aroma_triplet_and_capability_gate(hass, targets) -> None:
    (_, first_ctrl), (second, second_ctrl) = targets
    await hass.services.async_call(DOMAIN, SERVICE_RICHMAT_MH_AROMA, {
        "device_id": "bed", "mode2_startup_minutes": 5, "mode3_startup_minutes": 60,
        "mode3_pause_hours": 1,
    }, blocking=True)
    first_ctrl.richmat_mh_aroma.assert_awaited_once_with(5, 60, 1)
    second_ctrl.richmat_mh_aroma.assert_awaited_once_with(5, 60, 1)
    second_ctrl.supports_richmat_mh_aroma = False
    with pytest.raises(ServiceValidationError, match="does not support"):
        await hass.services.async_call(DOMAIN, SERVICE_RICHMAT_MH_AROMA, {
            "device_id": "bed", "mode2_startup_minutes": 5, "mode3_startup_minutes": 6,
            "mode3_pause_hours": 2,
        }, blocking=True)
    assert second.async_execute_controller_command.await_count == 1


async def test_cancellation_releases_the_preflighted_links(hass, targets) -> None:
    with (
        patch(
            "custom_components.adjustable_bed.services._execute_sided",
            side_effect=asyncio.CancelledError,
        ),
        patch(
            "custom_components.adjustable_bed.services._release_preflighted"
        ) as release,
        pytest.raises(asyncio.CancelledError),
    ):
        await hass.services.async_call(DOMAIN, SERVICE_RICHMAT_MH_AROMA, {
            "device_id": "bed", "mode2_startup_minutes": 5, "mode3_startup_minutes": 6,
            "mode3_pause_hours": 2,
        }, blocking=True)
    release.assert_awaited_once()


def test_service_descriptions_and_translations_cover_the_schema() -> None:
    services = yaml.safe_load((ROOT / "services.yaml").read_text())
    for name, fields in (
        (SERVICE_RICHMAT_MH_AROMA, {"device_id", "mode2_startup_minutes", "mode3_startup_minutes",
                                    "mode3_pause_hours", "side"}),
        (SERVICE_RICHMAT_MH_LIGHT_COLOR, {"device_id", "rgb_color", "side"}),
    ):
        assert set(services[name]["fields"]) == fields
        for filename in ("strings.json", "translations/en.json"):
            strings = yaml.safe_load((ROOT / filename).read_text())
            assert set(strings["services"][name]["fields"]) == fields


async def test_waist_alarm_sends_the_current_local_time(hass, targets) -> None:
    (_, controller), _ = targets
    now = datetime(2026, 10, 2, 23, 59)
    with patch("custom_components.adjustable_bed.beds.richmat_mh.controller.dt_util.now", return_value=now):
        await hass.services.async_call(DOMAIN, "set_alarm", {
            "device_id": "bed", "enabled": True, "mattress_side": "both", "time": "06:45:00",
            "massage_intensity": 2,
        }, blocking=True)
    controller.richmat_mh_waist_alarm.assert_awaited_once_with(
        enabled=True, waist_side="both", hour=6, minute=45, now_hour=23, now_minute=59,
        repeat="once", intensity=2,
    )


@pytest.mark.parametrize("mattress", [False, True])
async def test_each_target_reads_the_clock_after_preflight(hass, targets, mattress) -> None:
    """A reconnect in preflight or an earlier target can cross a minute boundary."""
    (first, first_ctrl), (_, second_ctrl) = targets
    from custom_components.adjustable_bed import services
    from custom_components.adjustable_bed.beds.richmat_mh import controller as richmat_mh_controller

    clock = [datetime(2026, 10, 2, 6, 40)]
    real_preflight = services._preflight_each

    async def slow_preflight(*args, **kwargs):
        clock[0] = datetime(2026, 10, 2, 6, 41)  # the preflight reconnect took a while
        return await real_preflight(*args, **kwargs)

    async def execute_first(command, **kwargs):
        await command(first_ctrl)
        clock[0] = datetime(2026, 10, 2, 6, 42)  # the first target's write took a while

    first.async_execute_controller_command.side_effect = execute_first
    data = {"device_id": ["a", "b"], "enabled": True, "time": "06:45:00"}
    data |= {"mattress_side": "both"} if mattress else {"wake_action": "tv"}
    with (
        patch("custom_components.adjustable_bed.services._preflight_each", slow_preflight),
        patch.object(richmat_mh_controller.dt_util, "now", side_effect=lambda: clock[0]),
    ):
        await hass.services.async_call(DOMAIN, "set_alarm", data, blocking=True)
    if not mattress:
        assert first_ctrl.richmat_mh_alarm.await_args.kwargs["minutes"] == 4
        assert second_ctrl.richmat_mh_alarm.await_args.kwargs["minutes"] == 3
    else:
        assert first_ctrl.richmat_mh_waist_alarm.await_args.kwargs["now_minute"] == 41
        assert second_ctrl.richmat_mh_waist_alarm.await_args.kwargs["now_minute"] == 42


async def test_light_colour_action_writes_every_target_with_a_light_page(hass, targets) -> None:
    (_, first_ctrl), (second, second_ctrl) = targets
    await hass.services.async_call(DOMAIN, SERVICE_RICHMAT_MH_LIGHT_COLOR, {
        "device_id": "bed", "rgb_color": [1, 2, 3],
    }, blocking=True)
    first_ctrl.set_light_color.assert_awaited_once_with((1, 2, 3))
    second_ctrl.set_light_color.assert_awaited_once_with((1, 2, 3))
    second_ctrl.supports_richmat_mh_light_color = False
    with pytest.raises(ServiceValidationError, match="does not support"):
        await hass.services.async_call(DOMAIN, SERVICE_RICHMAT_MH_LIGHT_COLOR, {
            "device_id": "bed", "rgb_color": [1, 2, 3],
        }, blocking=True)
    assert second.async_execute_controller_command.await_count == 1


def test_both_massage_zone_uses_head_and_foot_on_legacy_pages() -> None:
    _, controller = _target()
    controller.richmat_mh_alarm_massages = ("head_massage", "foot_massage")
    assert controller._massage_options("both") == ("head_massage", "foot_massage")
    controller.richmat_mh_alarm_massages = ("head_massage", "head_foot_massage")
    assert controller._massage_options("both") == ("head_foot_massage",)
    assert controller._massage_options("feet") == ()
