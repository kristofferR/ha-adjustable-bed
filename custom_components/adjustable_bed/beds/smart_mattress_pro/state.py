"""Feedback for one Smart Mattress Pro subscription."""

from __future__ import annotations

import math
from typing import Final

from ...codec import smart_mattress_pro as codec
from ...controller_state import StateKey, StateUpdate
from ...profiles import smart_mattress_pro as app
from ..entity_specs import ControllerStateSensorSpec

MODE: Final = StateKey[str]("smart_mattress_mode")
ACTIVITY: Final = StateKey[str]("smart_mattress_activity")
POSE: Final = StateKey[str | None]("smart_mattress_posture")
WEIGHT: Final = StateKey[float]("smart_mattress_weight")
HEIGHT: Final = StateKey[float]("smart_mattress_height")
AIR: Final = StateKey[float | None]("smart_mattress_cell_peak")
SURFACE: Final = StateKey[float | None]("smart_mattress_surface_peak")
SUPPORT: Final = StateKey[int]("smart_mattress_support_count")
PROGRAMS: Final = StateKey[int]("smart_mattress_programs")
HISTORY: Final = StateKey[str]("smart_mattress_history")
CELL_VALUES: Final = StateKey[list[float | None]]("cell_pressures")
SURFACE_VALUES: Final = StateKey[list[float]]("surface_pressures")
REGIONS: Final = StateKey[dict[str, list[int]]]("support_cells")
LABELS: Final = StateKey[dict[str, str]]("program_names")
RECORDS: Final = StateKey[list[dict[str, object]]]("pressure_history")
SENSORS: Final = (
    ControllerStateSensorSpec(
        MODE, MODE, MODE, "mdi:bed", entity_registry_enabled_default=True, entity_category=None
    ),
    ControllerStateSensorSpec(
        ACTIVITY,
        ACTIVITY,
        ACTIVITY,
        "mdi:airballoon",
        entity_registry_enabled_default=True,
        entity_category=None,
    ),
    ControllerStateSensorSpec(POSE, POSE, POSE, "mdi:human"),
    ControllerStateSensorSpec(WEIGHT, WEIGHT, WEIGHT, "mdi:scale"),
    ControllerStateSensorSpec(HEIGHT, HEIGHT, HEIGHT, "mdi:human-male-height"),
    ControllerStateSensorSpec(AIR, AIR, AIR, "mdi:gauge", attribute_keys=(CELL_VALUES,)),
    ControllerStateSensorSpec(
        SURFACE, SURFACE, SURFACE, "mdi:gauge", attribute_keys=(SURFACE_VALUES,)
    ),
    ControllerStateSensorSpec(SUPPORT, SUPPORT, SUPPORT, "mdi:human", attribute_keys=(REGIONS,)),
    ControllerStateSensorSpec(
        PROGRAMS, PROGRAMS, PROGRAMS, "mdi:format-list-bulleted", attribute_keys=(LABELS,)
    ),
    ControllerStateSensorSpec(HISTORY, HISTORY, HISTORY, "mdi:history", attribute_keys=(RECORDS,)),
)
_MODES: Final = ("Off", "Automatic", "Pressure relief")
_ACTIONS: Final = {preset.code: preset.name for preset in app.PRESETS} | {"B1": "Adjusting cells"}


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return None
    try:
        n = float(value)
    except ValueError, OverflowError:
        return None
    return n if math.isfinite(n) else None


def _support(value: object) -> list[StateUpdate]:
    if not isinstance(value, dict):
        return []
    regions = {
        label: codec.points(rows)
        for key, label in app.REGIONS.items()
        if isinstance(rows := value.get(key), list)
    }
    return [SUPPORT(len({cell for cells in regions.values() for cell in cells})), REGIONS(regions)]


class Feedback:
    def __init__(self) -> None:
        self.stream = codec.Stream()
        self.cells: list[float | None] = [None] * len(codec.CELL_ORDER)

    def receive(self, data: bytes) -> list[StateUpdate]:
        return [
            change
            for code, value in self.stream.feed(data)
            for change in self._updates(code, value)
        ]

    def _updates(self, code: str | None, value: object) -> list[StateUpdate]:
        changes: list[StateUpdate] = []
        if code is None:
            if isinstance(value, list) and value:
                changes += [HISTORY(value[-1]["time"]), RECORDS(value)]
        elif code == "D0" and isinstance(value, dict):
            changes += self._air(value.get("air_pressure"))
            changes += self._surface(value.get("surface_pressure"))
            for field, key in (("weight", WEIGHT), ("height", HEIGHT)):
                if (reading := _number(value.get(field))) is not None:
                    changes.append(key(reading))
            if isinstance(pose := value.get("pose"), (str, int)) and pose:
                first = str(pose).split(",")[0]
                changes.append(POSE(app.POSES.get(first)))
                changes += _support({} if first in ("0", "5", "9") else value.get("position"))
        elif code == "D1":
            changes += self._air(value)
        elif code == "D2":
            changes += self._surface(value)
        elif code == "D6":
            changes += _support(value)
        elif code == "A8" and str(value) in ("0", "1", "2"):
            changes.append(MODE(_MODES[int(str(value))]))
        elif code in ("M3", "M4"):
            changes.append(MODE(_MODES[1 if code == "M3" else 2] if value == "on" else _MODES[0]))
        elif code in ("A2", "SH"):
            return []
        elif value == "Start":
            changes.append(ACTIVITY(_ACTIONS.get(code, "Running")))
        elif value == "End":
            changes.append(ACTIVITY("Idle"))
        elif code == "A7" and isinstance(value, dict):
            labels = {k: v for k, v in value.items() if isinstance(v, str) and 0 < len(v) <= 255}
            changes += [PROGRAMS(len(labels)), LABELS(labels)]
        return changes

    def _air(self, values: object) -> list[StateUpdate]:
        cells = codec.pressures(values, self.cells)
        if cells is None:
            return []
        self.cells = cells
        return [AIR(max((p for p in cells if p is not None), default=None)), CELL_VALUES(cells)]

    @staticmethod
    def _surface(values: object) -> list[StateUpdate]:
        if not isinstance(values, list):
            return []
        samples = [number for v in values if (number := _number(v)) is not None]
        if len(samples) != len(values):
            return []
        return [SURFACE(max(samples, default=None)), SURFACE_VALUES(samples)]
