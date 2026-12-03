"""Structured controls for Taly's multi-field airbag and temperature operations."""

from __future__ import annotations

import math
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

import voluptuous as vol
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.exceptions import ServiceValidationError
from homeassistant.util import dt as dt_util
from homeassistant.util.json import JsonObjectType

from ...alarm import AlarmRequest
from ...codec import taly as wire
from ...const import DOMAIN
from ...errors import invalid
from ...import_executor import async_import_modules
from .airbag import AirbagAction
from .temperature import TemperatureAction

if TYPE_CHECKING:
    from ...paired_coordinator import BedChild
    from ..base import BedController
    from .controller import TalyController


class Action(Protocol):
    def validate(self, controller: TalyController) -> None: ...

    def execute(self, controller: TalyController) -> Awaitable[None]: ...


@dataclass(frozen=True, slots=True)
class BedAction:
    operation: str
    side: str = ""
    enabled: bool = True
    light_level: int = 0
    timer: int = 0
    hour: int = 0
    minute: int = 0
    weekdays: tuple[int, ...] = ()
    mode: str = "none"
    massage: bool = False
    ring: bool = False

    def validate(self, controller: TalyController) -> None:
        target = controller.target(wire.Family.BED, self.side)
        if self.operation == "save_all" and self.side:
            raise invalid("taly_target_unavailable")
        if self.operation.startswith("massage_") or self.operation == "save_massage":
            controller.require_massage(target)

    async def execute(self, controller: TalyController) -> None:
        if self.operation != "save_massage":
            self.validate(controller)
        match self.operation:
            case "light_power":
                await controller.bed_light(self.enabled, self.side)
            case "light_level":
                await controller.bed_light_level(self.light_level, self.side)
            case "light_timer" | "massage_timer":
                await controller.bed_timer(
                    self.timer, massage=self.operation == "massage_timer", side=self.side
                )
            case "massage_power":
                await controller.bed_massage(self.enabled, self.side)
            case "save_light" | "save_massage":
                await controller.save_comfort_memory(
                    light=self.operation == "save_light", side=self.side
                )
            case "save_all":
                alarm = AlarmRequest(
                    enabled=self.enabled,
                    hour=self.hour,
                    minute=self.minute,
                    weekdays=self.weekdays,
                    wake_action=self.mode,
                    massage=self.massage,
                    sound="alarm" if self.ring else "none",
                    reference_time=dt_util.now(),
                )
                await controller.bed_alarm(alarm, combined=True)
            case _:
                opcode = {
                    "massage_back_up": 0x10,
                    "massage_back_down": 0x11,
                    "massage_legs_up": 0x12,
                    "massage_legs_down": 0x13,
                    "massage_frequency_up": 0x14,
                    "massage_frequency_down": 0x15,
                }[self.operation]
                await controller.bed_massage_step(opcode, self.side)


def register_services(hass: HomeAssistant) -> None:
    from ...services import (
        ALL_COMMAND_RESOURCES,
        DEVICE_IDS,
        _call_targets,
        _capture_command_admission,
        _execute_preflighted,
        _family_command,
        _preflight_and_execute,
        _preflight_each,
        _release_preflighted,
        _Selection,
        _whole_number,
    )

    def finite(value: object) -> float:
        if isinstance(value, bool) or not isinstance(value, (int, float, str)):
            raise vol.Invalid("expected a finite number")
        try:
            parsed = float(value)
        except ValueError as err:
            raise vol.Invalid("expected a finite number") from err
        if not math.isfinite(parsed):
            raise vol.Invalid("expected a finite number")
        return parsed

    def _number(low: float, high: float, cast: type[int] | type[float] = int) -> vol.All:
        return vol.All(finite if cast is float else _whole_number, vol.Range(min=low, max=high))

    def register(
        service: str,
        family: wire.Family,
        create: Callable[..., Action],
        schema: dict[object, object],
    ) -> None:
        async def handle(call: ServiceCall) -> ServiceResponse:
            targets = _call_targets(call)
            save_selection = (
                _Selection.capture(targets)
                if family == wire.Family.BED and call.data["operation"] == "save_massage"
                else None
            )
            admissions = [
                _capture_command_admission(target, side, ALL_COMMAND_RESOURCES)
                for target, side in targets
            ]
            await async_import_modules(hass, "beds.taly.controller")
            from .controller import TalyController

            data = dict(call.data)
            data.pop("device_id")
            data["side"] = data.pop("slot", "")
            operation = data["operation"]
            required = {
                "light_power": ("enabled",),
                "massage_power": ("enabled",),
                "light_level": ("light_level",),
                "light_timer": ("timer",),
                "massage_timer": ("timer",),
                "pumps": ("pumps",),
                "pressure": ("chamber", "pressure"),
                "target_pressure": ("chamber", "pressure"),
                "save_pressures": ("pressures",),
                "save_sequence": ("steps",),
                "interval": ("interval",),
                "tolerance": ("upper", "lower"),
                "timer": ("hour", "minute", "end_hour", "end_minute"),
                "save_schedule": ("hour", "minute"),
                "save_all": ("hour", "minute"),
            }.get(operation, ())
            if operation == "save_alarm" and data.get("enabled", True):
                required = ("hour", "minute")
            if any(field not in data for field in required):
                raise invalid("taly_invalid_setting")
            action = create(**data)
            response: JsonObjectType = {}

            async def execute(controller: TalyController) -> None:
                await action.execute(controller)
                if call.return_response:
                    target = controller.target(family, data["side"])
                    response[controller.entry_id] = controller.feedback(target)

            if isinstance(action, BedAction) and save_selection is not None:

                async def check_massage(target: BedChild, controller: BedController) -> None:
                    if not isinstance(controller, TalyController):
                        raise invalid(
                            "feature_not_supported", device_name=target.name, feature="this action"
                        )
                    await controller.async_require_live_massage(action.side)

                try:
                    preflighted = await _preflight_each(
                        targets, check_massage, require_live=lambda c: isinstance(c, TalyController)
                    )
                except ServiceValidationError as err:
                    if err.translation_key != "bed_changed" or not save_selection.stopped():
                        raise
                    save_selection.require_unchanged(call)
                    return response if call.return_response else None
                if save_selection.stopped():
                    await _release_preflighted(preflighted)
                    save_selection.require_unchanged(call)
                    return response if call.return_response else None
                await _execute_preflighted(
                    targets,
                    preflighted,
                    _family_command(TalyController, execute),
                    admissions=admissions,
                    resource=None,
                )
            else:
                await _preflight_and_execute(
                    targets,
                    TalyController,
                    execute,
                    validate=action.validate,
                    resource=None,
                    admissions=admissions,
                )
            return response if call.return_response else None

        hass.services.async_register(
            DOMAIN,
            service,
            handle,
            supports_response=SupportsResponse.OPTIONAL,
            schema=vol.Schema(
                {
                    vol.Required("device_id"): DEVICE_IDS,
                    vol.Optional("slot"): vol.In(("left", "right")),
                    **schema,
                }
            ),
        )

    hour, minute, duration = _number(0, 23), _number(0, 59), _number(0, 2)
    day = _number(0, 6)
    enable_fields = {
        vol.Optional("hour"): hour,
        vol.Optional("minute"): minute,
        vol.Optional("enabled"): bool,
    }
    register(
        "taly_bed_comfort",
        wire.Family.BED,
        BedAction,
        {
            vol.Required("operation"): vol.In(
                (
                    "light_power",
                    "light_level",
                    "light_timer",
                    "massage_power",
                    "massage_timer",
                    "massage_back_up",
                    "massage_back_down",
                    "massage_legs_up",
                    "massage_legs_down",
                    "massage_frequency_up",
                    "massage_frequency_down",
                    "save_light",
                    "save_massage",
                    "save_all",
                )
            ),
            vol.Optional("light_level"): _number(0, 10),
            vol.Optional("timer"): _number(0, 3),
            vol.Optional("mode"): vol.In(("none", "zero_g", "memory_1")),
            vol.Optional("massage"): bool,
            vol.Optional("ring"): bool,
            vol.Optional("weekdays"): vol.All([day], vol.Length(max=7), vol.Coerce(tuple)),
            **enable_fields,
        },
    )
    action_step = vol.Schema(
        {
            vol.Required("chamber"): _number(1, 12),
            vol.Required("inflate"): _number(0, 6553.5, float),
            vol.Required("deflate"): _number(0, 6553.5, float),
        }
    )

    def steps(rows: list[dict[str, float]]) -> wire.Sequence:
        return tuple(
            (
                int(row["chamber"]) - 1,
                int(row["inflate"] * 10 + 0.5),
                int(row["deflate"] * 10 + 0.5),
            )
            for row in rows
        )

    register(
        "taly_airbag",
        wire.Family.AIRBAG,
        AirbagAction,
        {
            vol.Required("operation"): vol.In(
                (
                    "refresh",
                    "pumps",
                    "read_massage",
                    "massage",
                    "pressure",
                    "target_pressure",
                    "save_pressures",
                    "reset",
                    "interval",
                    "tolerance",
                    "timer",
                    "autofit_now",
                    "read_sequence",
                    "save_sequence",
                    "run_sequence",
                )
            ),
            vol.Optional("chamber"): _number(1, 12),
            vol.Optional("pressure"): _number(0, 50, float),
            vol.Optional("pressures"): vol.All(
                [_number(0, 50, float)], vol.Length(max=12), vol.Coerce(tuple)
            ),
            vol.Optional("mode"): _number(0, 255),
            vol.Optional("strength"): _number(0, 50, float),
            vol.Optional("duration"): _number(0, 5),
            vol.Optional("pumps"): _number(1, 4),
            vol.Optional("interval"): _number(10, 600),
            vol.Optional("upper"): _number(0, 6553.5, float),
            vol.Optional("lower"): _number(0, 6553.5, float),
            vol.Optional("end_hour"): hour,
            vol.Optional("end_minute"): minute,
            vol.Optional("weekdays"): vol.All([day], vol.Length(max=7), vol.Coerce(tuple)),
            vol.Optional("steps"): vol.All([action_step], vol.Length(max=12), steps),
            **enable_fields,
        },
    )
    register(
        "taly_temperature",
        wire.Family.TEMPERATURE,
        TemperatureAction,
        {
            vol.Required("operation"): vol.In(
                (
                    "refresh",
                    "save_schedule",
                    "save_alarm",
                    "run",
                    "super_cool",
                    "start",
                    "stop",
                    "subordinate",
                )
            ),
            vol.Optional("mode"): vol.All(
                vol.In(("heat", "cool")), lambda mode: 1 if mode == "heat" else 2
            ),
            vol.Optional("gear"): _number(10, 45),
            vol.Optional("duration"): duration,
            vol.Optional("subordinate"): bool,
            vol.Optional("cold_gear"): _number(10, 22),
            vol.Optional("hot_gear"): _number(28, 45),
            vol.Optional("cold_slave"): _number(0, 3),
            vol.Optional("hot_slave"): _number(0, 3),
            vol.Optional("cold_duration"): duration,
            vol.Optional("hot_duration"): duration,
            **enable_fields,
        },
    )
