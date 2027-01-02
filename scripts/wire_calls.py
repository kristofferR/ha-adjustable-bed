"""Construct command data explicitly and bind it on a connected controller.

Only the capture plan chooses a method, entity, service or gesture. Its ID is
for review. The same resolver executes the data during capture and replay.
"""

from __future__ import annotations

import asyncio
import datetime
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, replace
from typing import TYPE_CHECKING, Any, Literal

from scripts.wire_beds import FiniteProbe

if TYPE_CHECKING:
    from custom_components.adjustable_bed.alarm import AlarmRequest

type Description = dict[str, Any]
type Operation = Callable[[Any], Awaitable[Any]]


@dataclass(frozen=True)
class Steps:
    """Run a command's prerequisites and final action in one command context."""

    actions: tuple[Operation, ...]
    boundary: Callable[[], None] | None = None

    async def __call__(self, controller: Any) -> None:
        if not self.actions:
            raise ValueError("empty command sequence")
        for action in self.actions:
            if self.boundary:
                self.boundary()
            await action(controller)


def method(name: str, *args: Any, **kwargs: Any) -> Description:
    """Keep typed arguments until the capture instant is known."""
    return {"method": name, "args": list(args), "kwargs": kwargs}


def cover(key: str, action: Literal["open", "close", "stop"]) -> Description:
    return {"entity": "cover", "key": key, "action": action}


def timed_move(key: str, up: bool, duration_ms: int) -> Description:
    return {
        "entity": "cover",
        "key": key,
        "action": "timed_move",
        "up": up,
        "duration_ms": duration_ms,
    }


def stop(move: Description, scheduled: bool, after_s: float) -> Description:
    return {"stop_after_ms": round(after_s * 1000), "scheduled": scheduled, "move": move}


def press(key: str) -> Description:
    return {"entity": "button", "key": key, "action": "press"}


def set_value(
    kind: Literal["select", "switch", "number"], key: str, value: str | bool | float
) -> Description:
    return {"entity": kind, "key": key, "value": value}


def climate(
    key: str, *, power: bool | None = None, temperature: float | None = None
) -> Description:
    if (power is None) == (temperature is None):
        raise ValueError("choose exactly one of power or temperature")
    option = {"power": power} if power is not None else {"temperature": temperature}
    return {"entity": "climate", "key": key, **option}


def steps(*actions: Description) -> Description:
    return {"steps": list(actions)}


def live_alarm(request: AlarmRequest) -> Description:
    return steps(
        method("check_alarm", request),
        {**method("configure_alarm", request), "bind": "alarm_record_identity"},
    )


def _reference(value: datetime.datetime, start: datetime.datetime) -> str:
    if value.tzinfo is None and value == start.replace(tzinfo=None):
        return "local_wall"
    if value == start:
        return "local_start"
    raise ValueError("time argument must refer to the start of this capture")


def _time(reference: str, start: datetime.datetime) -> datetime.datetime:
    if reference == "local_wall":
        return start.replace(tzinfo=None)
    if reference == "local_start":
        return start
    raise ValueError(f"unknown time source {reference!r}")


def encode(value: Any, start: datetime.datetime) -> Any:
    """Encode a plan, including nested typed values, without inspecting a callable."""
    if value is None or isinstance(value, (int, str, float)):
        return value
    if isinstance(value, dict):
        return {k: encode(v, start) for k, v in value.items()}
    if isinstance(value, list):
        return [encode(v, start) for v in value]
    if isinstance(value, tuple):
        return {"tuple": [encode(v, start) for v in value]}
    if isinstance(value, datetime.datetime):
        return {"time": _reference(value, start)}
    from custom_components.adjustable_bed.alarm import AlarmRequest
    from custom_components.adjustable_bed.codec.ar_connect import Routine

    if isinstance(value, AlarmRequest):
        fields = asdict(value)
        # Keep existing alarm calls stable unless they opt into an overwrite.
        if not value.confirm_slot_overwrite:
            del fields["confirm_slot_overwrite"]
        for key in ("head_position", "foot_position", "lumbar_position", "light_color", "massage_mode"):
            if fields[key] is None:
                del fields[key]
        fields["reference_time"] = _reference(value.reference_time, start)
        fields["weekdays"] = list(value.weekdays)
        if value.record_identity is not None:
            fields["record_identity"] = list(value.record_identity)
        return {"alarm": fields}
    if isinstance(value, Routine):
        return {"routine": {**asdict(value), "weekdays": list(value.weekdays)}}
    raise TypeError(f"unrepresented call argument {type(value).__name__}")


def _decode(value: Any, start: datetime.datetime) -> Any:
    if isinstance(value, list):
        return [_decode(v, start) for v in value]
    if not isinstance(value, dict):
        return value
    if value.keys() == {"local_time"}:
        hour, minute = value["local_time"]
        return datetime.time(hour, minute)
    if value.keys() == {"tuple"}:
        return tuple(_decode(v, start) for v in value["tuple"])
    if value.keys() == {"time"}:
        return _time(value["time"], start)
    if value.keys() == {"alarm"}:
        from custom_components.adjustable_bed.alarm import AlarmRequest

        fields = dict(value["alarm"])
        fields["reference_time"] = _time(fields["reference_time"], start)
        fields["weekdays"] = tuple(fields["weekdays"])
        if fields["record_identity"] is not None:
            fields["record_identity"] = tuple(fields["record_identity"])
        return AlarmRequest(**fields)
    if value.keys() == {"routine"}:
        from custom_components.adjustable_bed.codec.ar_connect import Routine

        fields = dict(value["routine"])
        fields["weekdays"] = tuple(fields["weekdays"])
        return Routine(**fields)
    return {k: _decode(v, start) for k, v in value.items()}


def _service(call: Description, start: datetime.datetime) -> Operation:
    """Explicit service cases that prepare typed inputs or validate an action."""
    name = call["service"]
    data = _decode(call["data"], start)
    if name.startswith("motion_bed."):
        from custom_components.adjustable_bed.beds.motion_bed.services import (
            build_motion_bed_request,
        )

        request = build_motion_bed_request(name.replace(".", "_", 1), data)
        return lambda ctrl: ctrl.async_execute_motion_bed_write(request)
    if name == "ergobq.schedule":
        from custom_components.adjustable_bed.beds.ergobq.services import prepare_schedule

        return lambda ctrl: ctrl.publish(prepare_schedule(ctrl, data))
    if name in ("ergobq.custom_schedule", "ergobq.diy_schedule", "ergobq.run_diy"):
        from custom_components.adjustable_bed.codec import ergobq

        program_hex = data.pop("program_hex", None)
        program = bytes.fromhex(program_hex) if program_hex is not None else None
        if name == "ergobq.run_diy":
            mode = data["mode"] if program is not None else ergobq.integer(data["mode"], 11, 30)
            return lambda ctrl: ctrl.select_diy(mode, program)
        if name == "ergobq.custom_schedule":
            for zone in ("head", "legs"):
                if zone in data:
                    data[zone] = ergobq.Massage(**data[zone])
            if "light" in data:
                data["light"] = ergobq.Light(**data["light"])
            record = ergobq.custom_schedule(**data)
        else:
            record = ergobq.diy_schedule(**data, program=program)
        return lambda ctrl: ctrl.publish((ergobq.raw(41, record),))
    if name == "taly.airbag":
        from custom_components.adjustable_bed.beds.taly.airbag import AirbagAction

        return AirbagAction(**data).execute
    if name == "taly.temperature":
        from custom_components.adjustable_bed.beds.taly.temperature import TemperatureAction

        return TemperatureAction(**data).execute
    if name == "aireloom_adapt.archive":
        async def archive(ctrl: Any) -> None:
            response = await ctrl.download()
            await ctrl.download(erase_saved=response["archive"])

        return archive
    if name == "aireloom_adapt.quality":
        async def quality(ctrl: Any) -> None:
            await ctrl.quality("quality_high")
            await ctrl.quality("quality_wait")
            await asyncio.sleep(data["seconds"])
            await ctrl.quality("quality_compare")
            await ctrl.quality("quality_low")

        return quality
    if name == "mline.history_ack":
        async def acknowledge(ctrl: Any) -> None:
            history = await ctrl.read_history(**data)
            await ctrl.acknowledge_history(history["transfer"])

        return acknowledge
    if name == "cheerssleep.request":
        from custom_components.adjustable_bed.beds.cheerssleep.controller import (
            Request as CheersRequest,
        )

        if "rgb" in data:
            data["rgb"] = tuple(data["rgb"])
        cheers = CheersRequest(**data)
        return lambda ctrl: ctrl.execute_request(cheers)
    if name == "ai_bed.request":
        from custom_components.adjustable_bed.beds.ai_bed.requests import Request

        request = Request(**data)

        async def send(ctrl: Any) -> None:
            await ctrl.execute_request(request, await ctrl.prepare_request(request))

        return send
    if name == "sonicsleep.request":
        from custom_components.adjustable_bed.beds.sonicsleep.controller import (
            Request as SonicSleepRequest,
        )

        data["days"] = tuple(data.get("days", ()))
        sonic = SonicSleepRequest(**data)
        return lambda ctrl: ctrl.execute_request(sonic)
    if name == "skye_nightstand.reload_alarms":
        from custom_components.adjustable_bed.alarm import next_alarm_time
        from custom_components.adjustable_bed.beds.reverie.comfort import ReverieComfortRequest

        async def reload_alarms(ctrl: Any) -> None:
            now = datetime.datetime.now(start.tzinfo)
            entries = []
            for item in data["alarms"]:
                when = next_alarm_time(now, datetime.time.fromisoformat(item["at"]), include_now=True)
                requests = [ReverieComfortRequest(**setting) for setting in item["comforts"]]
                entries.append((int(when.timestamp() - now.timestamp()), requests))
            await ctrl.reload_alarms(entries)

        return reload_alarms
    if name in ("purple_powerbase.comfort", "skye_nightstand.comfort", "skye_nightstand.wake_up"):
        from custom_components.adjustable_bed.beds.reverie.comfort import ReverieComfortRequest

        comfort = ReverieComfortRequest(**data)
        if name == "skye_nightstand.wake_up":
            return lambda ctrl: ctrl.wake_up(comfort)
        return lambda ctrl: ctrl.async_set_comfort(comfort)
    if name == "bedgear.configure":
        from custom_components.adjustable_bed.beds.bedgear.controller import (
            Request as BedgearRequest,
        )

        if data.get("rgb") is not None:
            data["rgb"] = tuple(data["rgb"])
        bedgear = BedgearRequest(**data)
        return lambda ctrl: ctrl.configure(bedgear)
    if name == "betterliving2.diagnostic":
        from custom_components.adjustable_bed.beds.keeson.betterliving2 import require
        from custom_components.adjustable_bed.beds.keeson.betterliving2_services import (
            DiagnosticAction,
            execute_diagnostic_action,
        )

        action = DiagnosticAction(data["action"])
        return lambda ctrl: execute_diagnostic_action(require(ctrl), action)
    if name == "majestichome.request":
        from custom_components.adjustable_bed.beds.majestichome.requests import (
            Request as MajesticRequest,
        )

        data["weekdays"] = tuple(data.get("weekdays", ()))
        majestic = MajesticRequest(**data)

        async def send_majestic(ctrl: Any) -> None:
            await ctrl.execute_prepared(await ctrl.prepare_live(majestic))

        return send_majestic
    if name == "gmmotor.request":
        from custom_components.adjustable_bed.beds.gmmotor.requests import Request as GMRequest

        gm = GMRequest(**data)
        return lambda ctrl: ctrl.async_execute_gmmotor_request(gm)
    if name == "ultramatic.set_alarm":
        from custom_components.adjustable_bed.beds.ultramatic.state import AlarmSettings

        settings = AlarmSettings(**data)
        return lambda ctrl: ctrl.set_alarm(ctrl.prepare_alarm(settings))
    if name == "ultramatic.disable_alarm":
        return lambda ctrl: _disable_ultramatic_alarm(ctrl, **data)
    if name in ("hush_base.request", "luuna.request", "mlily_remote.request"):
        from custom_components.adjustable_bed.beds.casper_base.protocol import Request

        for field in ("days", "rgb"):
            if field in data:
                data[field] = tuple(data[field])
        request = Request(**data)
        return lambda ctrl: ctrl.async_execute_casper_base_request(request)
    if name == "doublesleep.request":
        from custom_components.adjustable_bed.beds.doublesleep.services import build_request

        return lambda ctrl: ctrl.request(build_request(data))
    if name in ("richmat_classic.request", "richmat_classic.resource"):
        if "local_time" in data:
            data["when"] = datetime.time(*data.pop("local_time"))
        if name == "richmat_classic.resource":
            from custom_components.adjustable_bed.beds.richmat_classic.resource_protocol import (
                Request as ResourceRequest,
            )

            resource = ResourceRequest(**data)
            return lambda ctrl: ctrl.execute_request(resource)
        from custom_components.adjustable_bed.beds.richmat_classic.requests import (
            Request as ClassicRequest,
        )

        classic = ClassicRequest(**data)
        return lambda ctrl: ctrl.async_execute_richmat_classic_request(classic)
    if name in ("goodvibe.request", "hjbed.request", "okimiki.request"):
        if "local_time" in data:
            hour, minute = data.pop("local_time")
            when = datetime.time(hour, minute)
            data["when"] = (
                datetime.datetime.combine(start.date(), when, start.tzinfo)
                if name != "hjbed.request"
                else when
            )
        if name == "hjbed.request":
            from custom_components.adjustable_bed.beds.hjbed.requests import Request as HJBedRequest

            hjbed = HJBedRequest(**data)
            return lambda ctrl: ctrl.async_execute_hjbed_request(hjbed)
        if name == "okimiki.request":
            from custom_components.adjustable_bed.beds.okimiki.services import (
                Request as OkimikiRequest,
            )

            if "days" in data:
                data["days"] = tuple(data["days"])
            okimiki = OkimikiRequest(**data)
            return lambda ctrl: ctrl.execute_request(okimiki.plan(ctrl))
        from custom_components.adjustable_bed.beds.goodvibe.services import (
            Request as GoodVibeRequest,
        )

        goodvibe = GoodVibeRequest(**data)
        return lambda ctrl: ctrl.async_execute_goodvibe_request(goodvibe.plan(ctrl))
    raise ValueError(f"unknown service operation {name!r}")


async def _disable_ultramatic_alarm(ctrl: Any, *, expect_unequal: bool | None = None) -> None:
    from custom_components.adjustable_bed.alarm import AlarmError

    if expect_unequal is None:
        # Earlier captures omitted the flag and only probed unequal AB records.
        expect_unequal = ctrl._side() == "AB"
    if expect_unequal:
        # The selected AB fixture has unequal records. A display fallback must
        # never authorize a combined overwrite.
        try:
            ctrl.prepare_alarm(None, disable=True)
        except AlarmError as error:
            if error.translation_key == "alarm_refresh_needed":
                return
            raise
        raise AssertionError("Unequal Ultramatic records authorized a combined disable")
    try:
        plan = ctrl.prepare_alarm(None, disable=True)
    except AlarmError as error:
        if error.translation_key == "alarm_already_off":
            return
        raise
    await ctrl.set_alarm(plan)


def resolve(controller: Any, call: Description, start: datetime.datetime) -> Operation:
    """Resolve spec callbacks at plan creation, before any commands run."""
    if "service" in call:
        return _service(call, start)
    if "steps" in call:
        if not call["steps"]:
            raise ValueError("empty command sequence")
        return Steps(tuple(resolve(controller, action, start) for action in call["steps"]))
    if "method" in call:
        name = call["method"]
        if not name.isidentifier() or name.startswith("_"):
            raise ValueError(f"invalid controller method {name!r}")
        args = [_decode(value, start) for value in call["args"]]
        kwargs = {key: _decode(value, start) for key, value in call["kwargs"].items()}
        if "side" in call:
            side = call["side"]
            if side not in ("left", "right", "both") or "bind" in call:
                raise ValueError("invalid side-scoped method")

            async def on_side(ctrl: Any) -> Any:
                with ctrl.side_scope(side):
                    return await getattr(ctrl, name)(*args, **kwargs)

            return on_side
        if "bind" in call:
            if (
                call["bind"] != "alarm_record_identity"
                or name != "configure_alarm"
                or len(args) != 1
                or kwargs
            ):
                raise ValueError("invalid live alarm binding")

            async def save(ctrl: Any) -> None:
                request = args[0]
                await ctrl.configure_alarm(
                    replace(request, record_identity=ctrl.alarm_record_identity(request))
                )

            return save
        return lambda ctrl: getattr(ctrl, name)(*args, **kwargs)
    platform = call["entity"]
    collection = {
        "cover": "motor_control_specs",
        "button": "controller_button_specs",
        "select": "controller_select_specs",
        "switch": "controller_switch_specs",
        "number": "controller_number_specs",
        "media_player": "controller_media_player_specs",
        "climate": "controller_temperature_specs",
    }[platform]
    spec = next((s for s in getattr(controller, collection) if s.key == call["key"]), None)
    if spec is None:
        raise ValueError(f"no {platform} spec with key {call['key']!r}")
    if platform == "cover":
        if call["action"] == "timed_move":
            move = spec.timed_move_fn
            if move is None:
                raise ValueError("no timed movement")
            if call.get("keywords"):
                return lambda ctrl: move(ctrl, up=call["up"], duration_ms=call["duration_ms"])
            return lambda ctrl: move(ctrl, call["up"], call["duration_ms"])
        return {"open": spec.open_fn, "close": spec.close_fn, "stop": spec.stop_fn}[call["action"]]
    if platform == "button":
        if call["action"] != "press":
            raise ValueError("unknown button action")
        confirmed = spec.confirmed_press_fn if spec.enforce_confirmation else None
        return confirmed or spec.press_fn
    if platform == "media_player":
        action = call["action"]
        if action == "set_power":
            enabled = call["value"]
            if spec.set_power_fn is None or type(enabled) is not bool:
                raise ValueError("unsupported speaker power")
            return lambda ctrl: spec.set_power_fn(ctrl, enabled)
        if action == "set_volume":
            level = call["value"]
            if (
                spec.set_volume_fn is None or type(level) is not int
                or not spec.volume_min <= level <= spec.volume_max
            ):
                raise ValueError("unsupported speaker volume")
            return lambda ctrl: spec.set_volume_fn(ctrl, level)
        media = {
            "play": spec.play_fn, "pause": spec.pause_fn,
            "next": spec.next_fn, "previous": spec.previous_fn,
        }.get(action)
        if media is None:
            raise ValueError("unsupported media player action")
        return media
    if platform == "climate":
        if ("power" in call) == ("temperature" in call):
            raise ValueError("choose exactly one of power or temperature")
        if "power" in call and type(call["power"]) is not bool:
            raise ValueError("climate power must be boolean")
        if "temperature" in call and type(call["temperature"]) not in (int, float):
            raise ValueError("climate temperature must be numeric")
        return lambda ctrl: spec.set_fn(ctrl, call.get("power"), call.get("temperature"))
    fn = spec.select_fn if platform == "select" else spec.set_fn
    return lambda ctrl: fn(ctrl, call["value"])


def leases(
    controller: Any, finite: FiniteProbe | None, *, timed: bool = False, control: str | None = None,
    motor_key: str | None = None,
    up: bool = False,
    pulse: bool = False,
) -> dict[str, Description]:
    """Prefer renewable motion. Distinguish finite cancellation probes explicitly."""
    execution = controller.execution
    if pulse and (timed or control is not None or finite is not None or execution.hold_for() != "stream"):
        raise ValueError("a pulsed lease requires a renewable cover stream")
    if timed and (finite is not None or execution.hold_for() is None):
        raise ValueError("timed leases require a renewable motor")
    if control is not None and (
        timed or finite is not None or control not in controller.held_control_options
        or not execution.hold_for(control)
    ):
        raise ValueError(f"invalid renewable control {control!r}")
    if execution.hold is None or finite is not None:
        probe = finite or FiniteProbe(cover("back", "open"), 90, 40)
        tap, expiry, stop = probe.move, probe.expire_ms, probe.stop_ms
        if probe.cancel_only and probe.mode != "finite_probe":
            raise ValueError("only finite taps support cancellation without a STOP action")
        return {
            f"lease:{end}": {
                "lease": end,
                "action": "up",
                "duration_ms": expiry,
                "end_after_ms": ms,
                "move": tap,
                "mode": probe.mode,
                "ceiling_ms": None,
                **({"cancel_only": True} if probe.cancel_only and end == "stop" else {}),
            }
            for end, ms in (("expire", expiry), ("stop", stop))
        }
    options = controller.held_control_options
    motor_stop = None
    extra = {}
    motors = controller.motor_control_specs
    preferred = next((s for s in motors if s.key == (motor_key or "back")), None)
    if motor_key is not None and preferred is None:
        raise ValueError(f"no renewable cover for {motor_key!r}")
    # Prefer a named hold over a cover that may offer finite pulses only.
    if motor_key is None and not timed and not pulse and (
        control is not None or "back_up" in options or execution.hold_controls is not None
        or (preferred is None and options)
    ):
        selected: str = control or (
            "back_up"
            if "back_up" in options and execution.hold_for("back_up")
            else next(key for key in options if execution.hold_for(key))
        )
        action = "up" if selected.endswith("_up") else selected
        if selected != "back_up":
            extra["resource"] = "motor:tv_lift" if selected == "tv_lift_up" else "motion"
        move = {
            "method": "hold_control",
            "args": [selected, execution.hold_ceiling_ms],
            "kwargs": {},
        }
    else:
        # The motor plan often finishes near the upper limit. Leave travel
        # for both sampled leases on a position-reporting receiver.
        action = "up" if up else "down"
        if not motors:
            raise ValueError("no renewable control or motor on this layout")
        motor = preferred or motors[0]
        if timed:
            if motor.timed_move_fn is None:
                raise ValueError(f"{motor.key} has no native timed move")
            move = timed_move(motor.key, up, execution.hold_ceiling_ms)
            if not controller.supports_stop_all and controller.auto_stops_on_idle:
                motor_stop = cover(motor.key, "stop")
        else:
            move = cover(motor.key, "open" if up else "close")
        if pulse:
            if motor.timed_move_fn is not None or motor.hold is not None:
                raise ValueError("pulsed leases require a cover without a native or named hold")
            extra["pulse_lease"] = True
        if motor.key != "back":
            extra["resource"] = motor.scheduler_resource or f"motor:{motor.key}"
    result: dict[str, Description] = {
        f"lease:{end}": {
            "lease": end,
            "action": action,
            "duration_ms": 2000,
            "end_after_ms": ms,
            "move": move,
            "mode": execution.hold,
            "ceiling_ms": execution.hold_ceiling_ms,
            **extra,
        }
        for end, ms in (("expire", 2000), ("stop", 1375))
    }
    if motor_stop is not None:
        # A cover's stop callback can end refresh without a global STOP opcode.
        result["lease:stop"]["stop"] = motor_stop
    return result
