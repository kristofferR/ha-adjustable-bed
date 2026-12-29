"""User-facing notification values for the current SUTA Smart Home panels."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from decimal import ROUND_HALF_UP, Decimal, localcontext
from typing import Final

from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.const import UnitOfTemperature

from ...controller_state import StateKey, StateUpdate
from ..entity_specs import ControllerStateSensorSpec

_BACK_ANGLE: Final = StateKey[int | None]("suta_second_back_angle")
_FOOT_ANGLE: Final = StateKey[int | None]("suta_second_foot_angle")
_MOON_TEMPERATURE: Final = StateKey[float | None]("suta_mattress_temperature")
_TEMPERATURE_SIDE: Final = StateKey[str | None]("suta_temperature_side")
WATER_LOW: Final = StateKey[bool | None]("suta_low_water")
_SIDES: Final = {1: "left", 2: "right"}
_PRESSURE: Final = {
    side: StateKey[str | None](f"suta_{name}_pressure") for side, name in _SIDES.items()
}
_PRESSURE_CHART: Final = {
    side: StateKey[dict[str, object] | None](f"suta_{name}_pressure_chart")
    for side, name in _SIDES.items()
}
_LEAK: Final = {
    side: StateKey[int | None](f"suta_{name}_airbag_leak") for side, name in _SIDES.items()
}
_CURRENT_TEMPERATURE: Final = {
    name: StateKey[int | None](f"suta_{name}_current_temperature") for name in _SIDES.values()
}
_REPORTED_SETPOINT: Final = {
    name: StateKey[int | None](f"suta_{name}_reported_setpoint") for name in _SIDES.values()
}
_CIRCULATION: Final = {
    name: StateKey[str | None](f"suta_{name}_circulation") for name in _SIDES.values()
}
_CHART_ZONES: Final = {1: "back", 4: "waist", 7: "hips", 10: "legs"}

RBHC_SENSORS: Final = tuple(
    ControllerStateSensorSpec(key, key, key, "mdi:angle-acute", "°")
    for key in (_BACK_ANGLE, _FOOT_ANGLE)
)
BINARY_SENSORS: Final = {
    "MOON": (
        ControllerStateSensorSpec(
            _MOON_TEMPERATURE,
            _MOON_TEMPERATURE,
            _MOON_TEMPERATURE,
            "mdi:thermometer",
            UnitOfTemperature.CELSIUS,
            attribute_keys=(_TEMPERATURE_SIDE,),
            suggested_display_precision=1,
            device_class=SensorDeviceClass.TEMPERATURE,
        ),
        *(
            ControllerStateSensorSpec(
                key,
                key,
                key,
                "mdi:chart-line",
                attribute_keys=(_PRESSURE_CHART[side],),
            )
            for side, key in _PRESSURE.items()
        ),
        *(
            ControllerStateSensorSpec(key, key, key, "mdi:alert-circle-outline")
            for key in _LEAK.values()
        ),
    ),
    "TEMP": (
        *(
            ControllerStateSensorSpec(
                key,
                key,
                key,
                "mdi:thermometer",
                UnitOfTemperature.CELSIUS,
                device_class=SensorDeviceClass.TEMPERATURE,
            )
            for keys in (_CURRENT_TEMPERATURE, _REPORTED_SETPOINT)
            for key in keys.values()
        ),
        *(ControllerStateSensorSpec(key, key, key, "mdi:pump") for key in _CIRCULATION.values()),
    ),
}


def _chart(values: tuple[float, ...]) -> dict[str, object]:
    # A float32 may need 39 integer digits when formatted for the chart.
    with localcontext(prec=45):
        labels = tuple(
            "low"
            if 0 < value < 11
            else str(Decimal(value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
            for value in values
        )
    return {
        "readings": labels,
        **{name: labels[i] for i, name in _CHART_ZONES.items() if i < len(labels)},
    }


def updates(family: str, report: Mapping[str, object]) -> Iterator[StateUpdate]:
    if family == "MOON":
        for side, name in _SIDES.items():
            prefix = f"side_{side}_"
            if isinstance(temperature := report.get(prefix + "temperature"), float):
                yield _MOON_TEMPERATURE(temperature)
                yield _TEMPERATURE_SIDE(name)
            if isinstance(values := report.get(prefix + "pressure"), tuple):
                yield _PRESSURE[side]("reported" if values else "cleared")
                yield _PRESSURE_CHART[side](_chart(values))
            if isinstance(leak := report.get(prefix + "leak_number"), int):
                yield _LEAK[side](leak)
    elif family == "TEMP":
        for side, name in _SIDES.items():
            temperature = report.get(f"{name}_temperature", report.get(f"{name}_current"))
            if isinstance(temperature, int):
                yield _CURRENT_TEMPERATURE[name](temperature)
            if isinstance(setpoint := report.get(f"side_{side}_setpoint"), int):
                yield _REPORTED_SETPOINT[name](setpoint)
            elif "displayed_setpoint" in report:
                # The power reply resets the app's display without naming either side.
                yield _REPORTED_SETPOINT[name](None)
            if isinstance(circulation := report.get(f"{name}_circulation"), int):
                yield _CIRCULATION[name]({0: "normal", 1: "high"}.get(circulation, "low"))
        if isinstance(water := report.get("water"), int):
            yield WATER_LOW(water != 0)
    elif isinstance(back := report.get("extra_1_raw"), int) and isinstance(
        foot := report.get("extra_2_raw"), int
    ):
        yield _BACK_ANGLE(back)
        yield _FOOT_ANGLE(foot)
