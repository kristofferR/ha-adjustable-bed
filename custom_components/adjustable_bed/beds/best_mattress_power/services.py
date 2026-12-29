"""Home Assistant actions for complete Best Mattress blanket and strip settings."""

from __future__ import annotations

from typing import TYPE_CHECKING

import voluptuous as vol
from homeassistant.const import CONF_DEVICE_ID
from homeassistant.helpers import config_validation as cv

from ...alarm import WEEKDAYS
from ...codec import richmat as codec
from ...const import DOMAIN, PAIR_CONNECTION_MODE_SEQUENTIAL
from ...errors import invalid
from ...import_executor import async_import_modules
from ...profiles.best_mattress import AFTER_SALES
from ...services import (
    DEVICE_IDS,
    SIDE_FIELD,
    _call_targets,
    _capture_command_admission,
    _execute_preflighted,
    _execute_sided_translated,
    _LiveCheck,
    _LiveCommandChecks,
    _pair_mode,
    _preflight_and_execute,
    _preflight_each,
    _release_preflighted,
    _Selection,
    _whole_number,
)
from .protocol import BlanketSchedule, week_mask

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant, ServiceCall

    from ...services import BedChild
    from ..base import BedController
    from .controller import BestMattressController

_TARGET = {vol.Required(CONF_DEVICE_ID): DEVICE_IDS, **SIDE_FIELD}


def _integer(low: int, high: int) -> vol.All:
    return vol.All(_whole_number, vol.Range(min=low, max=high))


def _clock_time(value: str):
    return cv.time(value).replace(second=0, microsecond=0)


async def handle_blanket(call: ServiceCall) -> None:
    targets = _call_targets(call)
    await async_import_modules(call.hass, "beds.best_mattress_power.controller")
    from .controller import BestMattressController

    operation = call.data["operation"]
    if operation == "condition":
        fields = {"mode", "zone_a", "zone_b"}
        if not fields <= call.data.keys():
            raise invalid("best_mattress_control_unavailable")
        cool = call.data["mode"] == "cool"
        low, high = (16, 25) if cool else (25, 55)
        zones = (call.data["zone_a"], call.data["zone_b"])
        if not all(low <= temperature <= high for temperature in zones):
            raise invalid("best_mattress_control_unavailable")

        async def execute(controller: BestMattressController) -> None:
            await controller._accessories.blanket_mode(cool, *zones)

    else:
        if "enabled" not in call.data or "minutes" not in call.data:
            raise invalid("best_mattress_control_unavailable")

        async def execute(controller: BestMattressController) -> None:
            await controller._accessories.blanket_delay(call.data["enabled"], call.data["minutes"])

    await _preflight_and_execute(
        targets,
        BestMattressController,
        execute,
        require_live=True,
        validate=lambda ctrl: ctrl._accessories.require_blanket(),
        admit=True,
    )


async def handle_sleep(call: ServiceCall) -> None:
    targets = _call_targets(call)
    await async_import_modules(call.hass, "beds.best_mattress_power.controller")
    from .controller import BestMattressController

    data = call.data
    zone = 1 if data["zone"] == "a" else 2
    restore = data["operation"] == "restore"
    schedule = None
    if not restore:
        fields = ("rem", "light", "deep", "awake")
        required = {*fields, "enabled", "mode", "start", "end", "keep", "automatic"}
        if not required <= data.keys():
            raise invalid("best_mattress_control_unavailable")
        schedule = BlanketSchedule(
            zone,
            data["enabled"],
            data["mode"] == "cool",
            data["start"],
            data["end"],
            week_mask((WEEKDAYS.index(day) for day in data["weekdays"]), True),
            data["keep"],
            0 if data["keep"] else data.get("delay_minutes", 0),
            (data["rem"], data["light"], data["deep"], data["awake"]),
            data["automatic"],
        )
        low, high = schedule.limits
        if (not schedule.keep and not 1 <= schedule.delay_minutes <= 60) or not all(
            low <= value <= high for value in schedule.temperatures
        ):
            raise invalid("best_mattress_control_unavailable")

    def validate(controller: BestMattressController) -> None:
        accessories = controller._accessories
        accessories.require_blanket()
        if restore and zone not in accessories.schedules:
            raise invalid("best_mattress_control_unavailable")

    async def execute(controller: BestMattressController) -> None:
        if schedule is None:
            await controller._accessories.restore_blanket(zone)
        else:
            await controller._accessories.blanket_schedule(schedule)

    await _preflight_and_execute(
        targets,
        BestMattressController,
        execute,
        require_live=True,
        validate=validate,
        admit=True,
    )


async def handle_strip(call: ServiceCall) -> None:
    targets = _call_targets(call)
    await async_import_modules(call.hass, "beds.best_mattress_power.controller")
    from .controller import BestMattressController

    value: int = call.data["minutes"]

    async def execute(controller: BestMattressController) -> None:
        timer = value.to_bytes(2, "big")
        frame = (
            codec.record_20_len(4, 2, 1, (0, *timer))
            if controller._accessories.has_groove
            else codec.light_timer(*(timer if value else b"\xff\xff"))
        )
        await controller._send(frame, before_write=controller._require_strip)

    await _preflight_and_execute(
        targets,
        BestMattressController,
        execute,
        require_live=True,
        validate=lambda ctrl: ctrl._require_strip(),
        admit=True,
    )


async def handle_after_sales(call: ServiceCall) -> None:
    targets = _call_targets(call)
    operation = call.data["operation"]
    if not call.data["developer_mode"] or (
        operation == "control_box_lock" and not call.data.get("confirmed")
    ):
        raise invalid("best_mattress_control_unavailable")
    selection = _Selection.capture(targets)
    admissions = [_capture_command_admission(parent, side) for parent, side in targets]
    await async_import_modules(call.hass, "beds.best_mattress_power.controller")
    from .controller import BestMattressController

    def check(_target: BedChild, controller: BedController) -> None:
        if not isinstance(controller, BestMattressController):
            raise invalid("best_mattress_control_unavailable")
        controller.validate_after_sales()

    async def execute(controller: BedController) -> None:
        assert isinstance(controller, BestMattressController)
        await controller.after_sales(operation)

    # The connection generation is part of admission even when the reported
    # version and model on a replacement receiver's link would look identical.
    links = _LiveCommandChecks(
        targets, lambda _: False, check,
        linked_receivers={child for group in selection.children for child in group},
        validate_selection=selection.require_running,
    )
    live = _LiveCheck(check, links)
    command = live.command(targets, execute)

    if len(targets) == 1 and len(selection.children[0]) == 1:
        parent, side = targets[0]
        if _pair_mode(parent) == PAIR_CONNECTION_MODE_SEQUENTIAL:
            # Reserve the replacement before checking its new link. A separate
            # preflight would queue behind the active cycle it must replace.
            async def execute_on_current_link(controller: BedController) -> None:
                live.preflight(selection.children[0][0], controller)
                await command(controller)

            await _execute_sided_translated(
                parent, side, execute_on_current_link,
                cancel_running=True, resource=None, admission=admissions[0],
            )
            return

    def best_mattress(controller: BedController) -> bool:
        return isinstance(controller, BestMattressController)

    preflighted = await _preflight_each(
        targets, live.preflight, require_live=best_mattress,
        retain_sequential_link=best_mattress, use_ready_link=True,
        admit_retained_link=selection.require_running,
    )
    try:
        links.require_current()
    except BaseException:
        await _release_preflighted(preflighted)
        raise
    await _execute_preflighted(
        targets,
        preflighted,
        command,
        cancel_running=True,
        resource=None,
        admissions=admissions,
        translate_side_errors=True,
    )


def register_services(hass: HomeAssistant) -> None:
    hass.services.async_register(
        DOMAIN,
        "best_mattress_blanket",
        handle_blanket,
        schema=vol.Schema(
            {
                **_TARGET,
                vol.Required("operation"): vol.In(("condition", "delay")),
                vol.Optional("mode"): vol.In(("warm", "cool")),
                vol.Optional("zone_a"): _integer(16, 55),
                vol.Optional("zone_b"): _integer(16, 55),
                vol.Optional("enabled"): cv.boolean,
                vol.Optional("minutes"): _integer(0, 1092),
            }
        ),
    )
    hass.services.async_register(
        DOMAIN,
        "best_mattress_blanket_sleep",
        handle_sleep,
        schema=vol.Schema(
            {
                **_TARGET,
                vol.Required("operation"): vol.In(("set", "restore")),
                vol.Required("zone"): vol.In(("a", "b")),
                vol.Optional("mode"): vol.In(("warm", "cool")),
                vol.Optional("enabled"): cv.boolean,
                vol.Optional("start"): _clock_time,
                vol.Optional("end"): _clock_time,
                vol.Optional("weekdays", default=[]): vol.All(cv.ensure_list, [vol.In(WEEKDAYS)]),
                vol.Optional("keep"): cv.boolean,
                vol.Optional("delay_minutes"): _integer(1, 60),
                vol.Optional("automatic"): cv.boolean,
                **{
                    vol.Optional(stage): _integer(16, 40)
                    for stage in ("rem", "light", "deep", "awake")
                },
            }
        ),
    )
    hass.services.async_register(
        DOMAIN,
        "best_mattress_strip",
        handle_strip,
        schema=vol.Schema(
            {
                **_TARGET,
                vol.Required("minutes"): _integer(0, 65535),
            }
        ),
    )
    hass.services.async_register(
        DOMAIN,
        "best_mattress_after_sales",
        handle_after_sales,
        schema=vol.Schema(
            {
                **_TARGET,
                vol.Required("operation"): vol.In(tuple(AFTER_SALES)),
                vol.Required("developer_mode"): cv.boolean,
                vol.Optional("confirmed"): cv.boolean,
            }
        ),
    )
