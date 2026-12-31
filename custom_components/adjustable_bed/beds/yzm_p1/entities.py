"""Home Assistant controls and status for direct YZM P1 beds."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Final

from ...card import CARD_CLIMATE, CARD_FIRMNESS
from ...controller_state import StateKey
from ...profiles import yzm_p1 as app
from ..base import require_controller
from ..catalog_buttons import Kind, catalog_button, save_button
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerHoldSpec,
    ControllerNumberSpec,
    ControllerSelectSpec,
    ControllerStateBinarySensorSpec,
    ControllerStateSensorSpec,
    ControllerSwitchSpec,
    sleep_flag_binary_sensor_spec,
    sleep_rate_sensor_spec,
)

if TYPE_CHECKING:
    from .controller import YzmP1Controller

LIFT: Final = tuple(StateKey[int | None](f"yzm_lift_{index}") for index in range(4))
FIRMNESS: Final = tuple(StateKey[int | None](f"yzm_firmness_{index}") for index in range(4))
FIRMNESS_CURRENT: Final = tuple(StateKey[int | None](f"yzm_firmness_current_{index}") for index in range(4))
TRACTION: Final = tuple(StateKey[bool | None](f"yzm_traction_{side}") for side in ("left", "right"))
HEAT: Final = StateKey[int | None]("yzm_heat")
ANTI_SNORE: Final = StateKey[bool | None]("yzm_anti_snore")
CHILD: Final = StateKey[bool | None]("yzm_child")
MODE: Final = StateKey[str | None]("yzm_mode")
PREGNANCY: Final = StateKey[bool | None]("yzm_pregnancy")
ALARM: Final = StateKey[str | None]("yzm_wake_schedule")
AIR_FILL: Final = StateKey[str | None]("yzm_air_fill_schedule")
SNORE_LEVEL: Final = StateKey[int | None]("yzm_snore_level")
WAKE_LEVEL: Final = StateKey[int | None]("yzm_wake_level")
SIDES: Final = ("left", "right")
FIRMNESS_LABELS: Final = ("Left head and foot", "Right head and foot", "Left waist", "Right waist")


@dataclass(frozen=True, slots=True)
class SleepKeys:
    heart: StateKey[int | None]
    breath: StateKey[int | None]
    snore: StateKey[bool | None]
    movement: StateKey[bool | None]
    minute_movement: StateKey[bool | None]


SLEEP: Final = tuple(SleepKeys(
    StateKey(f"yzm_heart_{side}"), StateKey(f"yzm_breath_{side}"),
    StateKey(f"yzm_snore_{side}"), StateKey(f"yzm_movement_{side}"),
    StateKey(f"yzm_movement_{side}_minute"),
) for side in SIDES)


def numbers(controller: YzmP1Controller) -> tuple[ControllerNumberSpec, ...]:
    from .controller import YzmP1Controller

    axes = ("Left head", "Left foot", "Right head", "Right foot")
    if controller.layout is app.Layout.MIRRORED:
        axes = ("Head", "Foot", "Right head", "Right foot")
    elif controller.layout is app.Layout.SHARED_FOOT or controller.profile.mindcloud:
        axes = ("Left head", "Foot", "Right head", "Right foot")
    extra = ()
    if controller.profile.ldfy and controller.endpoint == app.P1:
        extra = (ControllerNumberSpec(
            str(SNORE_LEVEL), str(SNORE_LEVEL), SNORE_LEVEL, 3, 7, 2,
            lambda bed, value: require_controller(bed, YzmP1Controller).snore_level(int(value)),
            cancel_running=False,
        ),)
    elif not controller.profile.ldfy:
        extra = (ControllerNumberSpec(
            str(HEAT), str(HEAT), HEAT, 0, 5, 1,
            lambda bed, value: require_controller(bed, YzmP1Controller).set_heat(int(value)),
            cancel_running=False, card=CARD_CLIMATE,
        ),)
    minimum, step = (15, 5) if controller.profile.yunzhimian else (0, 1)
    return (
        *(
            ControllerNumberSpec(
                str(LIFT[index]), "yzm_lift_level", LIFT[index], 0, 20, 1,
                lambda bed, value, axis=index: require_controller(bed, YzmP1Controller).set_level(axis, int(value)),
                translation_placeholders={"axis": axes[index]},
                target_identity=(controller.endpoint.write, controller.layout, index),
                assumed_state=controller.endpoint != app.P1,
                scheduler_resource="*",
            )
            for index in controller.lift_indices
        ),
        *(
            ControllerNumberSpec(
                str(FIRMNESS[index]), "yzm_firmness", FIRMNESS[index], minimum, 100, step,
                lambda bed, value, slot=index: require_controller(bed, YzmP1Controller).set_firmness(slot, int(value)),
                translation_placeholders={"zone": FIRMNESS_LABELS[index]},
                target_identity=(controller.version, index),
                cancel_running=False, card=CARD_FIRMNESS,
            )
            for index in controller.profile.firmness_indices(controller.version)
        ),
        *extra,
    )


def switches(controller: YzmP1Controller) -> tuple[ControllerSwitchSpec, ...]:
    from .controller import YzmP1Controller

    mode = ()
    if controller.profile.cisleep or controller.profile.yunzhimian:
        if controller.profile.cisleep:
            mode = (ControllerSwitchSpec(
                str(ANTI_SNORE), str(ANTI_SNORE),
                lambda bed, value: require_controller(bed, YzmP1Controller).set_mode("anti_snore", value),
                state_key=ANTI_SNORE,
            ),)
        mode = (
            *mode,
            ControllerSwitchSpec(
                str(CHILD), str(CHILD),
                lambda bed, value: require_controller(bed, YzmP1Controller).set_mode("child", value),
                state_key=CHILD,
            ),
        )
    traction = ()
    if controller.profile.traction(controller.version):
        traction = tuple(
            ControllerSwitchSpec(
                str(key), "yzm_traction",
                lambda bed, enabled, right=bool(index): require_controller(bed, YzmP1Controller).set_traction(right, enabled),
                state_key=key, assumed_state=True, translation_placeholders={"side": SIDES[index].capitalize()},
            )
            for index, key in enumerate(TRACTION)
        )
    return (*mode, *traction)


def buttons(controller: YzmP1Controller) -> tuple[ControllerButtonSpec, ...]:
    from .controller import AXES, YzmP1Controller

    sides = (False,) if controller.profile.cisleep or controller.layout is app.Layout.MIRRORED else (False, True)
    actions = dict.fromkeys(controller.profile.graphical_presets)
    if controller.supports_preset_flat:
        actions.pop("flat")
    if controller.profile.mindcloud:
        actions |= dict.fromkeys(("all_up", "all_down", "memory"))
    specs = []
    for right in sides:
        for name in actions:
            label = {
                "all_up": "Raise head and foot", "all_down": "Lower head and foot", "tv": "TV",
                "gold": "Gentle head lift", "leg_relax": "Leg relaxation",
            }.get(
                name, name.replace("_", " ").capitalize()
            )
            suffix = (" right" if right else " left") if len(sides) > 1 else ""
            spec = catalog_button(
                f"yzm_{name}{'_right' if right else ''}", f"{label}{suffix}",
                lambda bed, preset=name, other=right: require_controller(bed, YzmP1Controller).graphical_preset(
                    preset, right=other
                ),
                kind=Kind.PRESET, combine_sides=False, invalidates_position=True,
            )
            if spec is not None:
                specs.append(spec)
        if controller.profile.mindcloud:
            async def save(bed, other=right) -> None:
                await require_controller(bed, YzmP1Controller).graphical_preset("save_memory", right=other)
            specs.append(save_button(
                f"yzm_save_memory{'_right' if right else ''}", "Save memory right" if right else "Save memory",
                save, confirmed_press_fn=save, enforce_confirmation=True, combine_sides=False,
                cancel_movement=False,
            ))
    if controller.profile.mindcloud:
        for index in controller.lift_indices:
            for direction in ("up", "down"):
                control = f"{AXES[index]}_{direction}"
                prefix = "Left " if index == 0 and controller.layout is not app.Layout.MIRRORED else ""
                label = f"{prefix}{AXES[index].replace('_', ' ')} {direction}".capitalize()
                spec = catalog_button(
                    f"yzm_{control}", label,
                    lambda bed, axis=index, increment=1 if direction == "up" else -1:
                        require_controller(bed, YzmP1Controller).step(axis, increment),
                    kind=Kind.MOTOR, hold=ControllerHoldSpec(control, tap_before_hold=True), combine_sides=False,
                    invalidates_position=True,
                )
                if spec is not None:
                    specs.append(spec)
    return tuple(specs)


def selects(controller: YzmP1Controller) -> tuple[ControllerSelectSpec, ...]:
    from .controller import YzmP1Controller

    if not controller.profile.mindcloud:
        return ()
    return (ControllerSelectSpec(
        str(MODE), str(MODE), MODE, tuple(app.MINDCLOUD_MODES),
        lambda bed, option: require_controller(bed, YzmP1Controller).set_mindcloud_mode(app.MINDCLOUD_MODES[option]),
    ),)


def state_sensors(controller: YzmP1Controller) -> tuple[ControllerStateSensorSpec, ...]:
    if controller.endpoint != app.P1:
        return ()
    air_fill = () if controller.profile.cisleep else (
        ControllerStateSensorSpec(str(AIR_FILL), str(AIR_FILL), AIR_FILL, "mdi:calendar-clock"),
    )
    reported = ()
    if controller.profile.snapshots:
        reported = (
            ControllerStateSensorSpec(str(WAKE_LEVEL), str(WAKE_LEVEL), WAKE_LEVEL, "mdi:alarm"),
            *(ControllerStateSensorSpec(str(key), str(key), key, "mdi:bed-outline")
              for index, key in enumerate(FIRMNESS)
              if index not in controller.profile.firmness_indices(controller.version)),
        )
        if controller.profile.yunzhimian:
            reported = (*reported, ControllerStateSensorSpec(
                str(SNORE_LEVEL), str(SNORE_LEVEL), SNORE_LEVEL, "mdi:sleep",
            ))
    return (
        *reported,
        ControllerStateSensorSpec(str(ALARM), str(ALARM), ALARM, "mdi:alarm"),
        *air_fill,
        *(
            ControllerStateSensorSpec(
                str(key), str(key), key, "mdi:bed-outline"
            )
            for index, key in enumerate(FIRMNESS_CURRENT)
            if controller.profile.snapshots or index in controller.profile.firmness_indices(controller.version)
        ),
        *(
            replace(sleep_rate_sensor_spec(kind, str(key), key, side, has_unit=False), entity_registry_enabled_default=False)
            for side, keys in zip(SIDES, SLEEP, strict=True)
            for kind, key in (("heart_rate", keys.heart), ("breathing_rate", keys.breath))
        ),
    )


def state_flags(controller: YzmP1Controller) -> tuple[ControllerStateBinarySensorSpec, ...]:
    if controller.endpoint != app.P1:
        return ()
    sleep = tuple(
        replace(
            sleep_flag_binary_sensor_spec(
                kind, str(key), key, side,
                attribute_keys=(keys.minute_movement,) if controller.profile.snapshots and kind == "body_movement" else (),
            ),
            entity_registry_enabled_default=False,
        )
        for side, keys in zip(SIDES, SLEEP, strict=True)
        for kind, key in (("snoring", keys.snore), ("body_movement", keys.movement))
    )
    if controller.profile.ldfy:
        return (
            *sleep,
            ControllerStateBinarySensorSpec(str(ANTI_SNORE), str(ANTI_SNORE), ANTI_SNORE, "mdi:sleep"),
            ControllerStateBinarySensorSpec(str(CHILD), str(CHILD), CHILD, "mdi:account-child"),
            ControllerStateBinarySensorSpec(str(PREGNANCY), str(PREGNANCY), PREGNANCY, "mdi:bed-outline"),
        )
    if controller.profile.cisleep:
        return (*sleep, ControllerStateBinarySensorSpec(str(PREGNANCY), str(PREGNANCY), PREGNANCY, "mdi:bed-outline"))
    return sleep
