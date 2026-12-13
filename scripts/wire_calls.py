"""Data form of the pilot's controller calls and entity operations.

Capture describes the existing callables. Replay resolves only these descriptions
on the connected controller. Never infer a method or its arguments from a row ID.
"""

from __future__ import annotations

import datetime
import inspect
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass
from types import FunctionType
from typing import Any

from scripts.wire_beds import FiniteProbe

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


def _encode(value: Any, start: datetime.datetime) -> Any:
    from custom_components.adjustable_bed.alarm import AlarmRequest

    if isinstance(value, tuple):
        return {"tuple": list(value)}
    if isinstance(value, AlarmRequest):
        if value.reference_time != start:
            raise ValueError("alarm needs an explicit reference time")
        return {"alarm": {
            **asdict(value), "weekdays": list(value.weekdays),
            "reference_time": "local_start",
        }}
    return value


def _decode(value: Any, start: datetime.datetime) -> Any:
    if isinstance(value, dict) and "tuple" in value:
        return tuple(value["tuple"])
    if isinstance(value, dict) and "alarm" in value:
        from custom_components.adjustable_bed.alarm import AlarmRequest

        fields = dict(value["alarm"])
        if fields["reference_time"] != "local_start":
            raise ValueError("unknown alarm time source")
        fields["reference_time"] = start
        fields["weekdays"] = tuple(fields["weekdays"])
        if fields["record_identity"] is not None:
            fields["record_identity"] = tuple(fields["record_identity"])
        return AlarmRequest(**fields)
    return value


def _cover(name: str) -> Description:
    key, action = name.rsplit("_", 1)
    return {"entity": "cover", "key": key, "action": action}


def describe(name: str, fn: Operation, start: datetime.datetime) -> Description:
    """Translate only the plan shapes proven by the pilot families."""
    if isinstance(fn, Steps):
        return {"steps": [describe("", action, start) for action in fn.actions]}
    if getattr(fn, "__qualname__", "").startswith("_method.<locals>."):
        bound = inspect.getclosurevars(fn).nonlocals
        return {
            "method": bound["name"],
            "args": [_encode(a, start) for a in bound["args"]],
            "kwargs": {k: _encode(v, start) for k, v in bound["kwargs"].items()},
        }
    platform, _, key = name.partition(":")
    if platform == "cover":
        return _cover(key)
    if platform == "stop":
        args = inspect.getclosurevars(fn).nonlocals
        return {
            "stop_after_ms": round(args["after_s"] * 1000),
            "scheduled": getattr(fn, "__name__", "") == "run_scheduled",
            "move": _cover(key),
        }
    if platform == "button":
        return {"entity": platform, "key": key, "action": "press"}
    if platform in {"select", "switch", "number", "climate"}:
        key, _, _ = key.partition("=")
        if not isinstance(fn, FunctionType) or not fn.__defaults__:
            raise ValueError(f"missing {platform} argument for {name}")
        value = fn.__defaults__[-1]
        if platform == "climate":
            field = "power" if isinstance(value, bool) else "temperature"
            return {"entity": platform, "key": key, field: value}
        return {"entity": platform, "key": key, "value": value}
    raise ValueError(f"command needs an explicit representation: {name}")


def resolve(controller: Any, call: Description, start: datetime.datetime) -> Operation:
    """Resolve spec callbacks at plan creation, before any commands run."""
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
        return lambda ctrl: getattr(ctrl, name)(*args, **kwargs)
    platform = call["entity"]
    collection = {
        "cover": "motor_control_specs",
        "button": "controller_button_specs",
        "select": "controller_select_specs",
        "switch": "controller_switch_specs",
        "number": "controller_number_specs",
        "climate": "controller_temperature_specs",
    }[platform]
    spec = next((s for s in getattr(controller, collection) if s.key == call["key"]), None)
    if spec is None:
        raise ValueError(f"no {platform} spec with key {call['key']!r}")
    if platform == "cover":
        return {"open": spec.open_fn, "close": spec.close_fn, "stop": spec.stop_fn}[call["action"]]
    if platform == "button":
        confirmed = spec.confirmed_press_fn if spec.enforce_confirmation else None
        return confirmed or spec.press_fn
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


def leases(controller: Any, finite: FiniteProbe | None) -> dict[str, Description]:
    """Prefer renewable motion. Distinguish finite cancellation probes explicitly."""
    execution = controller.execution
    if execution.hold is None or finite is not None:
        probe = finite or FiniteProbe(_cover("back_open"), 90, 40)
        tap, expiry, stop = probe.move, probe.expire_ms, probe.stop_ms
        return {
            f"lease:{end}": {
                "lease": end, "action": "up", "duration_ms": expiry, "end_after_ms": ms,
                "move": tap, "mode": probe.mode, "ceiling_ms": None,
            }
            for end, ms in (("expire", expiry), ("stop", stop))
        }
    options = controller.held_control_options
    extra = {}
    motors = controller.motor_control_specs
    back = next((s for s in motors if s.key == "back"), None)
    # Prefer a named hold over a cover that may offer finite pulses only.
    if "back_up" in options or execution.hold_controls is not None or (back is None and options):
        control = ("back_up" if "back_up" in options and execution.hold_for("back_up")
                   else next(key for key in options if execution.hold_for(key)))
        action = "up" if control.endswith("_up") else control
        if control != "back_up":
            extra["resource"] = "motor:tv_lift" if control == "tv_lift_up" else "motion"
        move = {"method": "hold_control", "args": [control, execution.hold_ceiling_ms], "kwargs": {}}
    else:
        # The motor plan often finishes near the upper limit. Leave travel
        # for both sampled leases on a position-reporting receiver.
        action = "down"
        if not motors:
            raise ValueError("no renewable control or motor on this layout")
        motor = back or motors[0]
        move = _cover(f"{motor.key}_close")
        if motor.key != "back":
            extra["resource"] = motor.scheduler_resource or f"motor:{motor.key}"
    return {
        f"lease:{end}": {
            "lease": end, "action": action, "duration_ms": 2000, "end_after_ms": ms, "move": move,
            "mode": execution.hold, "ceiling_ms": execution.hold_ceiling_ms, **extra,
        }
        for end, ms in (("expire", 2000), ("stop", 1375))
    }
