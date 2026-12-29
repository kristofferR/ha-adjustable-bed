"""Complete, explicit bed schedule, massage, scene and DIY requests."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Any

import voluptuous as vol
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import config_validation as cv

from ...codec import ergobq as codec
from ...codec import ergobq_schedule as schedules
from ...command_scheduler import check_first_frame
from ...const import DOMAIN, PAIR_CONNECTION_MODE_SEQUENTIAL
from ...errors import invalid
from ...import_executor import async_import_modules
from ...profiles.ergobq import MODES, SCENES

if TYPE_CHECKING:
    from ...services import BedChild, BedTarget
    from ..base import BedController
    from .controller import ErgoBQController

_WEEKDAYS = ("sunday", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday")


def _catalog(entries: list[dict[str, Any]]) -> tuple[schedules.DiyMetadata, ...]:
    return tuple(schedules.DiyMetadata(
        entry.get("mode"), entry.get("mode_type"), entry.get("program_hex"),
    ) for entry in entries)


def prepare_schedule(
    controller: ErgoBQController, data: Mapping[str, Any],
) -> tuple[codec.DP, ...]:
    task, status = data["task"], data["status"]
    current = controller.uses_product_layout
    if status == 0 and data.get("confirmed") is not True and current:
        raise invalid("confirmation_required", action="delete the ErgoBQ schedule")
    reported = controller.reported_schedule(task) if data["kind"] == "reported" else None
    hour = data.get("hour", reported.hour if reported is not None else None)
    minute = data.get("minute", reported.minute if reported is not None else None)
    if hour is None or minute is None:
        raise ValueError("A complete schedule needs a time")
    repeat = (
        sum(1 << (_WEEKDAYS.index(day) + 1) for day in set(data["weekdays"]))
        if "weekdays" in data else reported.repeat if reported is not None else 0
    )
    header = task, status, repeat, hour, minute
    if not current and ({"mode_type", "catalog", "refreshed_catalog"} & data.keys()):
        raise ValueError("Schedule catalog options require ErgoBQ 1.9")
    if data["kind"] == "diy" or (
        reported is not None and isinstance(reported.actions, schedules.DiyAction)
    ):
        if not current:
            mode = codec.integer(data.get("mode", 11), 11, 30)
            record = codec.diy_schedule(*header, mode, _program(data.get("program_hex")))
        else:
            if reported is not None and isinstance(reported.actions, schedules.DiyAction):
                action = reported.actions
                mode = data.get("mode", action.mode)
                program_hex = data.get("program_hex", action.program.hex() if action.program is not None else None)
            else:
                program_hex = data.get("program_hex")
                default_mode = 11 if "mode_type" not in data and not (program_hex or "").strip() else None
                mode = data.get("mode", default_mode)
            mode_type = data.get(
                "mode_type", 0 if (program_hex or "").strip() else 1 if mode is not None else None,
            )
            metadata = schedules.DiyMetadata(mode, mode_type, program_hex)
            metadata = metadata.with_catalog(_catalog(data.get("catalog", [])))
            metadata = metadata.with_catalog(_catalog(data.get("refreshed_catalog", [])), refresh=True)
            record = metadata.encode(*header)
    else:
        actions = reported.actions if reported is not None else None
        if isinstance(actions, schedules.CustomActions):
            record = codec.custom_schedule(
                *header, position=actions.position, scene=actions.scene,
                massage=actions.massage, sync=actions.sync,
                head=actions.head, legs=actions.legs, light=actions.light, current=current,
            )
        else:
            record = codec.custom_schedule(
                *header, position=data["position"],
                scene=255 if data["scene"] == "none" else SCENES[data["scene"]],
                massage=data["massage"], sync=data["sync_massage"],
                head=_massage(data["head"]), legs=_massage(data["legs"]),
                light=codec.Light(**data["light"]), current=current,
            )
    entries = (codec.raw(41, record),)
    codec.publish(entries)
    return entries


def register_services(hass: HomeAssistant) -> None:
    from ...services import (
        ALL_COMMAND_RESOURCES,
        DEVICE_IDS,
        SIDE_FIELD,
        _call_targets,
        _capture_command_admission,
        _command_targets,
        _execute_preflighted,
        _family_command,
        _pair_mode,
        _preflight_and_execute,
        _preflight_each,
        _ready_connection_generation,
        _release_preflighted,
        _whole_number,
        controller_as,
    )

    async def handle(call: ServiceCall) -> None:
        data = call.data
        if call.service == "ergobq_unlink" and data.get("confirmed") is not True:
            raise invalid("confirmation_required", action="unlink the ErgoBQ receiver")
        if (
            call.service == "ergobq_scene"
            and data["operation"] in ("save", "restore")
            and data.get("confirmed") is not True
        ):
            raise invalid("confirmation_required", action=f"{data['operation']} the ErgoBQ scene")
        targets = _call_targets(call)
        if call.service == "ergobq_unlink" and sum(len(_command_targets(p, s)) for p, s in targets) != 1:
            raise invalid("one_bed_only")
        admissions = [
            _capture_command_admission(c, side, ALL_COMMAND_RESOURCES) for c, side in targets
        ]
        reported = call.service == "ergobq_schedule" and data["kind"] == "reported"
        if reported and data["status"] == 0 and data.get("confirmed") is not True:
            raise invalid("confirmation_required", action="delete the ErgoBQ schedule")

        reported_targets = {
            (parent, side): _command_targets(parent, side) for parent, side in targets
        } if reported else {}
        offline = {
            child for children in reported_targets.values() for child in children
            if _ready_connection_generation(child) is None
        }
        sequential_writers: dict[BedTarget, BedChild] = {}
        for (parent, _), children in reported_targets.items():
            if _pair_mode(parent) != PAIR_CONNECTION_MODE_SEQUENTIAL:
                continue
            if len(children) != 1 or sequential_writers.get(parent, children[0]) is not children[0]:
                raise invalid("live_capabilities_sequential")
            sequential_writers[parent] = children[0]
        entries: tuple[codec.DP, ...] = ()
        program: bytes | None = None
        try:
            if call.service == "ergobq_diy":
                program = bytes.fromhex((data.get("program_hex") or "").strip()) or None
                if program is None:
                    codec.integer(data["mode"], 11, 30)
                codec.publish(codec.run_diy(data["mode"], program, current=True))
            elif call.service == "ergobq_scene":
                entries = (
                    codec.enumeration(
                        {"recall": 6, "save": 7, "restore": 8}[data["operation"]],
                        SCENES[data["scene"]],
                    ),
                )
            if entries:
                codec.publish(entries)
            if call.service == "ergobq_massage":
                _massage(data).encode()
        except ValueError as err:
            raise invalid("ergobq_request_invalid") from err
        await async_import_modules(hass, "beds.ergobq.controller")
        from .controller import ErgoBQController

        async def write_schedule(controller: ErgoBQController, request: tuple[codec.DP, ...]) -> None:
            await controller.publish(
                request,
                wait_for_delete=data["status"] == 0 and any(
                    _pair_mode(parent) == PAIR_CONNECTION_MODE_SEQUENTIAL
                    and any(child.controller is controller for child in _command_targets(parent, side))
                    for parent, side in targets
                ),
            )

        def validate(controller: ErgoBQController) -> None:
            try:
                if call.service == "ergobq_schedule":
                    prepare_schedule(controller, data)
            except ValueError as err:
                raise invalid("ergobq_request_invalid") from err

        async def execute(controller: ErgoBQController) -> None:
            if call.service == "ergobq_massage":
                await controller.set_massage(data["zone"], _massage(data))
            elif call.service == "ergobq_unlink":
                await controller.unlink(data["phase"])
            elif call.service == "ergobq_schedule":
                await write_schedule(controller, prepare_schedule(controller, data))
            else:
                await controller.publish(entries)

        if reported or call.service == "ergobq_diy":
            schedule_edits: dict[ErgoBQController, tuple[tuple[codec.DP, ...], Callable[[], None]]] = {}
            schedule_links: dict[BedChild, ErgoBQController] = {}
            diy_selections: dict[BedChild, tuple[ErgoBQController, Callable[[], None] | None]] = {}

            def ensure_admission() -> None:
                if any(
                    _capture_command_admission(parent, side, admission.resources) != admission
                    for (parent, side), admission in zip(targets, admissions, strict=True)
                ):
                    raise invalid("action_stopped")

            async def validate_selection(child: BedChild, controller: BedController) -> None:
                family = controller_as(controller, ErgoBQController)
                if family is None or reported and not family.uses_product_layout:
                    raise invalid(
                        "feature_not_supported", device_name=child.name, feature="this action",
                    )
                if reported and (child in offline or family.awaiting_startup_schedules):
                    ensure_admission()
                    await family.wait_for_startup_schedules()
                    ensure_admission()
                try:
                    if reported:
                        request = prepare_schedule(family, data)
                        schedule_edits[family] = request, family.guard_schedule(data["task"])
                        schedule_links[child] = family
                    else:
                        if program is not None and not family.uses_product_layout:
                            codec.diy_program(program)
                        diy_selections[child] = family, family.diy_reselection(data["mode"], program)
                except ValueError as err:
                    raise invalid("ergobq_request_invalid") from err

            async def execute_reported(controller: ErgoBQController) -> None:
                if (edit := schedule_edits.get(controller)) is None:
                    raise invalid("bed_changed")
                request, _ = edit

                def submitted(accepted: bool) -> None:
                    if accepted:
                        schedule_edits.pop(controller, None)
                    else:
                        schedule_edits[controller] = edit

                check_edits()
                with check_first_frame(check_edits, on_submission=submitted):
                    await write_schedule(controller, request)

            def check_edits() -> None:
                for _, guard in schedule_edits.values():
                    guard()

            async def execute_diy(controller: ErgoBQController) -> None:
                intent = next(
                    ((source, guard) for child, (source, guard) in diy_selections.items()
                     if child.controller is controller or source is controller),
                    None,
                )
                if intent is None:
                    raise invalid("bed_changed")
                source, guard = intent
                if guard is None:
                    await controller.select_diy(data["mode"], program, reselect=False)
                    return
                if source is not controller:
                    raise invalid("bed_changed")
                guard()
                with check_first_frame(guard):
                    await controller.select_diy(data["mode"], program, reselect=True)

            preflighted = await _preflight_each(
                targets,
                validate_selection,
                inspection=reported,
                require_live=(
                    lambda controller: isinstance(controller, ErgoBQController) and controller.awaiting_startup_schedules
                ) if reported else None,
                linked_receivers=offline,
                retain_sequential_link=(lambda _: True) if sequential_writers else None,
                admit_retained_link=ensure_admission,
            )
            try:
                check_edits()
            except BaseException:
                await _release_preflighted(preflighted)
                raise
            await _execute_preflighted(
                targets, preflighted, _family_command(
                    ErgoBQController, execute_reported if reported else execute_diy,
                ),
                cancel_running=True, resource=None, admissions=admissions,
                expected_controllers={
                    route: schedule_links[sequential_writers[route[0]]]
                    for route in reported_targets if route[0] in sequential_writers
                },
            )
            return

        await _preflight_and_execute(
            targets,
            ErgoBQController,
            execute,
            validate=validate,
            cancel_running=True,
            resource=None,
            admissions=admissions,
        )

    def integer(low: int, high: int):
        return vol.All(_whole_number, vol.Range(min=low, max=high))

    def massage(intensity: int, minutes: int):
        return {
            vol.Optional("on", default=False): cv.boolean,
            vol.Optional("intensity", default=0): integer(0, intensity),
            vol.Optional("mode", default="wave"): vol.In(MODES),
            vol.Optional("minutes", default=0): integer(0, minutes),
        }

    light = {
        vol.Optional("on", default=False): cv.boolean,
        vol.Optional("brightness", default=0): integer(0, 255),
        vol.Optional("red", default=0): integer(0, 255),
        vol.Optional("green", default=0): integer(0, 255),
        vol.Optional("blue", default=0): integer(0, 255),
        vol.Optional("minutes", default=0): integer(0, 255),
    }
    mode_type = vol.Any(None, integer(0, 255))
    catalog = [vol.Schema({
        vol.Optional("mode"): integer(0, 255),
        vol.Optional("mode_type"): mode_type,
        vol.Optional("program_hex"): str,
    })]
    schemas = {
        "ergobq_schedule": {
            vol.Required("task"): integer(1, 5),
            vol.Required("status"): integer(0, 2),
            vol.Optional("weekdays"): [vol.In(_WEEKDAYS)],
            vol.Optional("hour"): integer(0, 23),
            vol.Optional("minute"): integer(0, 59),
            vol.Optional("kind", default="custom"): vol.In(("custom", "diy", "reported")),
            vol.Optional("position", default=False): cv.boolean,
            vol.Optional("scene", default="flat"): vol.In((*SCENES, "none")),
            vol.Optional("massage", default=False): cv.boolean,
            vol.Optional("sync_massage", default=False): cv.boolean,
            vol.Optional("head", default=dict): vol.Schema(massage(255, 255)),
            vol.Optional("legs", default=dict): vol.Schema(massage(255, 255)),
            vol.Optional("light", default=dict): vol.Schema(light),
            vol.Optional("mode"): vol.Any(None, integer(0, 255)),
            vol.Optional("mode_type"): mode_type,
            vol.Optional("program_hex"): str,
            vol.Optional("catalog"): catalog,
            vol.Optional("refreshed_catalog"): catalog,
            vol.Optional("confirmed", default=False): cv.boolean,
        },
        "ergobq_diy": {vol.Required("mode"): integer(0, 255), vol.Optional("program_hex"): str},
        "ergobq_massage": {vol.Required("zone"): vol.In(("head", "legs")), **massage(5, 60)},
        "ergobq_scene": {
            vol.Required("operation"): vol.In(("recall", "save", "restore")),
            vol.Required("scene"): vol.In(SCENES),
            vol.Optional("confirmed", default=False): cv.boolean,
        },
        "ergobq_unlink": {
            vol.Required("phase"): integer(2, 3),
            vol.Required("confirmed"): cv.boolean,
        },
    }
    for name, fields in schemas.items():
        hass.services.async_register(
            DOMAIN,
            name,
            handle,
            schema=vol.Schema(
                {
                    vol.Required("device_id"): DEVICE_IDS,
                    **SIDE_FIELD,
                    **fields,
                }
            ),
        )


def _program(value: str | None) -> bytes | None:
    return (
        codec.diy_program(bytes.fromhex(value.strip()))
        if value is not None and value.strip()
        else None
    )


def _massage(data) -> codec.Massage:
    return codec.Massage(data["on"], data["intensity"], MODES.index(data["mode"]), data["minutes"])
