"""Typed actions for state-relative lift, firmness fitting and air-fill schedules."""

from __future__ import annotations

import math
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING

import voluptuous as vol
from homeassistant.const import CONF_DEVICE_ID
from homeassistant.core import HomeAssistant, ServiceCall

from ...alarm import WEEKDAYS
from ...const import DOMAIN
from ...errors import invalid
from ...import_executor import async_import_modules
from ...profiles import yzm_p1 as app
from ...services import (
    DEVICE_IDS,
    _call_targets,
    _capture_command_admission,
    _preflight_and_execute,
    _whole_number,
)

if TYPE_CHECKING:
    from .controller import YzmP1Controller


def _integer(low: int, high: int) -> vol.All:
    return vol.All(_whole_number, vol.Range(min=low, max=high))


def _level(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (float, int, str)):
        raise vol.Invalid("expected a finite number")
    try:
        level = float(value)
    except (ValueError, OverflowError) as err:
        raise vol.Invalid("expected a finite number") from err
    if not math.isfinite(level):
        raise vol.Invalid("expected a finite number")
    return level


async def _run(
    call: ServiceCall,
    command: Callable[[YzmP1Controller], Awaitable[None]],
    *,
    mindcloud_only: bool = False,
    moves: bool = False,
) -> None:
    targets = _call_targets(call)
    admissions = [_capture_command_admission(parent, side) for parent, side in targets]
    await async_import_modules(call.hass, "beds.yzm_p1.controller")
    from .controller import YzmP1Controller

    await _preflight_and_execute(
        targets, YzmP1Controller, command, admissions=admissions,
        supported=(lambda bed: not bed.profile.cisleep) if mindcloud_only else None,
        resource="*", cancel_running=moves,
    )


async def _lift(call: ServiceCall) -> None:
    action, scope = call.data["action"], call.data["scope"]
    amount = call.data.get("level")
    if action in ("raise", "lower", "set"):
        if amount is None or action == "set" and amount > 20:
            raise invalid("yzm_p1_option")
    elif amount not in (None, 0):
        raise invalid("yzm_p1_option")
    if action in app.VOICE_PRESETS:
        allowed = ("all", "left", "right") if action in app.SIDE_SCOPED_PRESETS else ("all",)
        if scope not in allowed:
            raise invalid("yzm_p1_option")
    await _run(call, lambda bed: bed.scoped_lift(action, scope, amount or 0), moves=True)


async def _firmness(call: ServiceCall) -> None:
    action, scope, amount = (call.data[key] for key in ("action", "scope", "level"))
    await _run(call, lambda bed: bed.scoped_firmness(action, scope, amount))


async def _heat(call: ServiceCall) -> None:
    value = int(call.data["level"])
    await _run(call, lambda bed: bed.set_heat(value))


async def _fit(call: ServiceCall) -> None:
    if not call.data["confirmed"]:
        raise invalid("confirmation_required", action="start firmness fitting")
    right = call.data["mattress_side"] == "right"
    target = call.data.get("level")
    if target is None:
        fields = ("weight", "age", "alternative", "sleep_position")
        if not all(field in call.data for field in fields):
            raise invalid("yzm_p1_option")
        target = app.fitting_target(*(call.data[field] for field in fields))
    elif any(field in call.data for field in ("weight", "age", "alternative", "sleep_position")):
        raise invalid("yzm_p1_option")
    cycles = call.data["cycles"]
    await _run(call, lambda bed: bed.fitting(right, target, cycles), moves=True)


async def _air_fill(call: ServiceCall) -> None:
    data = call.data
    enabled = data.get("enabled")
    days = tuple(WEEKDAYS.index(name) for name in data.get("weekdays", ()))
    if enabled is False:
        days = ()
    elif "weekdays" not in data or enabled is True and not days:
        raise invalid("yzm_p1_air_fill_days")
    await _run(
        call, lambda bed: bed.schedule(data["hour"], data["minute"], days, air_fill=True),
        mindcloud_only=True,
    )


def register_services(hass: HomeAssistant) -> None:
    for name, handler, fields in (
        ("yzm_p1_lift", _lift, {
            vol.Required("action"): vol.In(("raise", "lower", "set", "flat", *app.VOICE_PRESETS)),
            vol.Required("scope"): vol.In(tuple(app.LIFT_SCOPES)),
            vol.Optional("level"): vol.All(_level, vol.Range(min=0, max=255)),
        }),
        ("yzm_p1_firmness", _firmness, {
            vol.Required("action"): vol.In(("increase", "decrease", "set")),
            vol.Required("scope"): vol.In(tuple(app.FIRMNESS_SCOPES)),
            vol.Required("level"): vol.All(_level, vol.Range(min=0, max=100)),
        }),
        ("yzm_p1_heat", _heat, {vol.Required("level"): vol.All(_level, vol.Range(min=0, max=5))}),
        ("yzm_p1_fit", _fit, {
            vol.Required("mattress_side"): vol.In(("left", "right")),
            vol.Optional("level"): _integer(15, 85),
            vol.Optional("weight"): vol.All(vol.Coerce(float), vol.Range(min=10, max=500)),
            vol.Optional("age"): _integer(5, 120),
            vol.Optional("alternative"): bool,
            vol.Optional("sleep_position"): _integer(0, 2),
            vol.Optional("cycles", default=1): _integer(1, 3),
            vol.Required("confirmed"): bool,
        }),
        ("yzm_p1_air_fill", _air_fill, {
            vol.Required("hour"): _integer(0, 23),
            vol.Required("minute"): _integer(0, 59),
            vol.Optional("weekdays"): [vol.In(WEEKDAYS)],
            vol.Optional("enabled"): bool,
        }),
    ):
        hass.services.async_register(
            DOMAIN, name, handler, schema=vol.Schema({vol.Required(CONF_DEVICE_ID): DEVICE_IDS, **fields})
        )
