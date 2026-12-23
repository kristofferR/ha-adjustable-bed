"""AI MATTRESS entities for the selected screens and the live motor layout."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from typing import TYPE_CHECKING

from homeassistant.const import UnitOfTemperature, UnitOfTime

from ...card import CARD_CLIMATE, CARD_FIRMNESS
from ...codec.stareep_mi import frame
from ...const import CONF_BLE_DEVICE_NAME
from ...errors import BedNotConnectedError
from ...profiles import ai_mattress as app
from ...profiles.sensai import MOTOR_LEVEL, SIDES
from ..base import BedController, require_controller
from ..catalog_buttons import Kind, catalog_button
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerNumberSpec,
    ControllerSelectSpec,
    ControllerStateBinarySensorSpec,
    ControllerStateSensorSpec,
    ControllerSwitchSpec,
    ControllerTemperatureSpec,
    sleep_rate_sensor_spec,
)
from ..sensai import state as s
from . import pad, state
from .commands import Commands

if TYPE_CHECKING:
    from ..builder import BuildContext


async def build_controller(ctx: BuildContext) -> AiMattressController:
    name = ctx.data.get(CONF_BLE_DEVICE_NAME)
    profile = app.identify(name, ctx.manufacturer_data)
    if (
        profile is None
        or ctx.client is not None
        and (ctx.live_device_name != name or not app.admits(ctx.advertisement_local_name))
    ):
        raise BedNotConnectedError("ai_mattress_receiver")
    return AiMattressController(ctx, profile)


def _bed(controller: BedController) -> AiMattressController:
    return require_controller(controller, AiMattressController)


class AiMattressController(Commands):
    @property
    def controller_entity_discovery_complete(self) -> bool:
        return not self.route.motors or self.motor_count is not None

    @property
    def unavailable_controller_entity_keys(self) -> tuple[str, ...]:
        keys = list(super().unavailable_controller_entity_keys)
        if self.route.motors and "right" not in self.motor_sides:
            keys.append(f"controller_number_{state.FLAT['right']}")
        if self.route.pad and not self.dual:
            keys.extend((s.POWER["right"], f"controller_number_{pad.HOURS['right']}"))
        return tuple(keys)

    def controller_button_available(self, key: str) -> bool:
        if key.endswith("_limit") or key.endswith("_limits") or key == "mattress_quality":
            return self.route.settings and (
                len(self.profile.sides) == 2
                or not key.endswith(("_right_head_travel_limit", "_head_travel_limit"))
                or "_left_head_" in key
            )
        if key.startswith("mattress_timer_"):
            index = int(key.endswith("right"))
            return self.route.pad and self.modes[index] == 0x13
        return super().controller_button_available(key)

    def _buttons(self) -> Iterator[ControllerButtonSpec]:
        for spec in super()._buttons():
            if self.controller_button_available(spec.key):
                yield spec
        extras = [
            (
                "restore",
                "Factory reset" if self.route.factory_reset else "Restore mattress settings",
                lambda c: _bed(c).write_command(
                    frame(b"\xee\x01" if _bed(c).route.factory_reset else b"\xb3\x01")
                ),
            ),
        ]
        if self.route.settings:
            extras.append(("quality", "Run mattress quality test", lambda c: _bed(c).quality()))
        if self.route.heat:
            extras.append(
                ("schedules", "Apply all heat schedules", lambda c: _bed(c).apply_schedules())
            )
        if self.route.pad:
            if not self.route.forced_single:
                extras.extend(
                    [
                        ("linked", "Link pad zones", lambda c: _bed(c).change_layout(False)),
                        (
                            "dual",
                            "Separate pad zones and copy left plans",
                            lambda c: _bed(c).change_layout(True),
                        ),
                    ]
                )
            for side in SIDES:
                extras.append(
                    (
                        f"timer_{side}",
                        f"Replace {side} pad program with timer",
                        lambda c, k=side: _bed(c).timer(k, 0, confirmed=True),
                    )
                )
        for key, label, press in extras:
            button = catalog_button(
                "mattress_" + key,
                label,
                press,
                kind=Kind.EXTRA,
                config=True,
                enabled=False,
                requires_live_connection=True,
                requires_confirmation=True,
                enforce_confirmation=True,
            )
            if button is not None:
                yield button
        if self.route.model == "sofa":
            button = catalog_button(
                "mattress_recall",
                "Recall support level",
                lambda c: _bed(c).sofa_memory(),
                kind=Kind.PRESET,
            )
            if button is not None:
                yield button

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        result = []
        if self.route.model == "sofa":
            for op, key in state.SOFA.items():
                result.append(
                    ControllerNumberSpec(
                        key,
                        key,
                        key,
                        0,
                        10 if op == 0xF4 else 100,
                        1,
                        lambda c, v, o=op: _bed(c).sofa(o, v),
                    )
                )
        for side in SIDES:
            if self.route.pad:
                if side == "left" or not self.route.forced_single:
                    key = pad.HOURS[side]
                    result.append(
                        ControllerNumberSpec(
                            key,
                            key,
                            key,
                            0,
                            12,
                            1,
                            lambda c, v, k=side: _bed(c).timer(k, v),
                            UnitOfTime.HOURS,
                            card=CARD_CLIMATE,
                        )
                    )
            elif self.route.model == "L22":
                key = state.L22[side]
                result.append(
                    ControllerNumberSpec(
                        key,
                        key,
                        key,
                        15,
                        100,
                        1,
                        lambda c, v, k=side: _bed(c).l22(k, v),
                        card=CARD_FIRMNESS,
                    )
                )
            elif side in self.profile.sides:
                result.extend(self._numbers(side))
            elif side in self.motor_sides:
                for axis, levels in s.LEVEL.items():
                    key = levels[side]
                    result.append(
                        ControllerNumberSpec(
                            key,
                            key,
                            key,
                            *MOTOR_LEVEL,
                            lambda c, v, a=axis: _bed(c).motor("right", a, v),
                        )
                    )
            if side in self.motor_sides:
                key = state.FLAT[side]
                result.append(
                    ControllerNumberSpec(
                        key,
                        key,
                        key,
                        0,
                        60,
                        1,
                        lambda c, v, k=side: _bed(c).flat_timer(k, v),
                        UnitOfTime.MINUTES,
                    )
                )
        return tuple(result)

    @property
    def controller_temperature_specs(self) -> tuple[ControllerTemperatureSpec, ...]:
        return tuple(
            replace(
                spec,
                max_temperature=40,
                set_fn=lambda c, p, t, k=side: _bed(c).pad_climate(k, p, t),
            )
            for side, spec in zip(SIDES, super().controller_temperature_specs, strict=False)
            if side == "left" or not self.route.forced_single
        )

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        if self.route.pad:
            return (
                ControllerSwitchSpec(
                    pad.BUZZER,
                    pad.BUZZER,
                    lambda c, on: _bed(c)._change(
                        frame(bytes((0x93, on, 255))), pad.BUZZER(on), pending=0xE7
                    ),
                    state_key=pad.BUZZER,
                ),
            )
        return super().controller_switch_specs

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        specs = [
            spec
            for spec in super().controller_select_specs
            if (not self.route.pad or spec.key in s.INTENSITY.values())
            and (self.route.settings or spec.key not in s.INTENSITY.values())
        ]
        if self.route.model == "sofa":
            for i, key in enumerate(state.SOFA_MODE):
                specs.append(
                    ControllerSelectSpec(
                        key,
                        key,
                        key,
                        tuple(app.SOFA_MODES[i]),
                        lambda c, v, j=i: _bed(c).sofa_mode(j, v),
                    )
                )
        if self.route.pad:
            specs.extend(
                (
                    ControllerSelectSpec(
                        pad.FAN,
                        pad.FAN,
                        pad.FAN,
                        app.PAD_FANS,
                        lambda c, v: _bed(c).fan(v),
                        card=CARD_CLIMATE,
                    ),
                    ControllerSelectSpec(
                        pad.UNIT,
                        pad.UNIT,
                        pad.UNIT,
                        ("celsius", "fahrenheit"),
                        lambda c, v: _bed(c).change_unit(v),
                        available_fn=lambda c: _bed(c).switchable,
                    ),
                    ControllerSelectSpec(
                        pad.MITE,
                        pad.MITE,
                        pad.MITE,
                        tuple(pad.MODES),
                        lambda c, v: _bed(c).anti_mite(v),
                        card=CARD_CLIMATE,
                    ),
                )
            )
        return tuple(specs)

    async def fan(self, option: str) -> None:
        code = app.PAD_FANS.index(option)
        await self._change(
            frame(bytes((0xF4, code, code))), pad.FAN(option), pending=0xE7, check=self._pad_check
        )

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        result = list(super().controller_state_binary_sensor_specs)
        if self.route.pad:
            for key in (pad.DUAL, *pad.HEATING.values(), *([pad.BELT] if self.route.belt else [])):
                result.append(ControllerStateBinarySensorSpec(key, key, key, "mdi:water"))
        return tuple(result)

    def _sensors(self) -> Iterator[ControllerStateSensorSpec]:
        for spec in super()._sensors():
            if self.route.settings or spec.key not in s.WINDOW.values():
                yield spec
        keys = [state.RESTORED, state.UPDATE]
        if self.route.settings:
            keys.append(state.QUALITY)
        if self.route.heat:
            keys.extend(state.HEAT_PLAN.values())
        if self.route.zones:
            keys.extend(state.AIR_TIME[k] for k in self.profile.sides)
        if self.route.model == "L22":
            for key in state.ACTUAL.values():
                yield ControllerStateSensorSpec(key, key, key, "mdi:gauge")
        for side in self.motor_sides:
            keys.append(state.REMAINING[side])
            if side not in self.profile.sides:
                key = s.PRESET[side]
                yield ControllerStateSensorSpec(
                    key, key, key, "mdi:bed", entity_registry_enabled_default=True
                )
        if self.route.pad:
            keys.extend((pad.RESERVATION, pad.ERROR))
            yield ControllerStateSensorSpec(
                pad.AMBIENT, pad.AMBIENT, pad.AMBIENT, "mdi:thermometer", UnitOfTemperature.CELSIUS
            )
            for side in SIDES[:1] if self.route.forced_single else SIDES:
                keys.append(pad.COUNTDOWN[side])
                keys.extend(slot[side] for slot in pad.PLAN)
                yield sleep_rate_sensor_spec("heart_rate", s.HEART[side], s.HEART[side], side)
                yield sleep_rate_sensor_spec("breathing_rate", s.BREATH[side], s.BREATH[side], side)
        for key in keys:
            yield ControllerStateSensorSpec(key, key, key, "mdi:information")
