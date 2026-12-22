"""Plan the app's profile actions before sending any part of a sequence."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, replace
from typing import Any

import voluptuous as vol

from ...codec import adaptiq as wire
from ...profiles.adaptiq import POSTURES, ZERO, Position, base_levels

EDIT = ("edit_zone", "store_edit", "onboarding_edit")
IMPORT = ("preview_code", "import_code")
SLOT_ACTIONS = (
    "assign",
    "remove",
    "unassign",
    "onboarding_toggle",
    "onboarding_assign",
    "onboarding_remove",
    "save_main",
    "save_position",
    "save_profile",
    "select_profile",
    "generate",
)
OPERATIONS = ("apply", "reset", "reset_zones", "select_posture", *EDIT, *IMPORT, *SLOT_ACTIONS)


def _five(low: int, high: int) -> vol.All:
    return vol.All(
        vol.Any(list, tuple),
        vol.Coerce(list),
        [vol.All(int, vol.Range(min=low, max=high))],
        vol.Length(min=5, max=5),
    )


_POSITION = {
    "base": _five(1, 11),
    "posture": vol.In(POSTURES),
    "general": vol.All(int, vol.Range(min=-15, max=15)),
    "adjustments": _five(-30, 30),
}
_STORED = vol.Schema(
    {
        "selected": _POSITION,
        "positions": {vol.Optional(vol.In(wire.SLOTS)): _POSITION},
        "assigned": vol.All(vol.Any(list, tuple), vol.Coerce(list), [vol.In(wire.SLOTS)]),
        "enabled": bool,
        "reapply": bool,
        "defined_body": bool,
        vol.Optional("separate_position", default=False): bool,
    },
    required=True,
)


@dataclass(frozen=True, slots=True)
class Comfort:
    selected: Position
    defined_body: bool
    positions: dict[str, Position] = field(default_factory=dict)
    assigned: tuple[str, ...] = ()
    enabled: bool = False
    reapply: bool = False
    separate_position: bool = False

    @property
    def complete(self) -> bool:
        return all(key in self.assigned for key in wire.SLOTS)

    def stored(self) -> dict[str, object]:
        return asdict(self)

    @classmethod
    def restore(cls, data: dict[str, Any]) -> Comfort:
        def position(item: dict[str, Any]) -> Position:
            return Position(
                tuple(item["base"]), item["posture"], item["general"], tuple(item["adjustments"])
            )

        try:
            saved = _STORED(data)
        except vol.Invalid as err:
            raise ValueError("Invalid comfort settings") from err
        positions = {key: position(item) for key, item in saved["positions"].items()}
        if (
            any(p.posture != k for k, p in positions.items())
            or not set(saved["assigned"]) <= positions.keys()
        ):
            raise ValueError("Invalid posture assignment")
        return cls(
            position(saved["selected"]),
            saved["defined_body"],
            positions,
            tuple(saved["assigned"]),
            saved["enabled"],
            saved["reapply"],
            saved["separate_position"],
        )

    def slot_plan(self, following: list[wire.Write], posture: str | None = None) -> Plan:
        keys = (posture,) if posture is not None else tuple(wire.SLOTS)
        # An assigned preset can also encode as five zeroes. Keep the clear
        # intent separate from the payload for interrupted writes.
        clears = {wire.SLOTS[key]: key for key in keys if key not in self.assigned}
        # A failed write or lost link must never leave detection using a cleared slot.
        writes = []
        if clears:
            writes.append(wire.detection(False))
        for key in keys:
            levels = self.positions[key].levels if key in self.assigned else wire.EMPTY
            writes.append(wire.slot(key, levels))
        return Plan(self, [*writes, *following], clears)


@dataclass(frozen=True, slots=True)
class Plan:
    state: Comfort | None
    writes: list[wire.Write]
    clears: dict[str, str] = field(default_factory=dict)


def sweep(values: tuple[float, ...]) -> list[wire.Write]:
    return [wire.target(i, level) for i, level in enumerate(values, 1)]


def plan(
    previous: Comfort | None,
    operation: str,
    *,
    body: str | None = None,
    weight_kg: int | None = None,
    posture: str | None = None,
    general: int | None = None,
    adjustments: list[int] | None = None,
    zone: int | None = None,
    level: float | None = None,
    comfort_code: str | None = None,
    enabled: bool | None = None,
    reapply: bool | None = None,
    assigned: bool | None = None,
) -> Plan:
    """Input can describe a new profile or edit the current selection in place."""
    if operation not in OPERATIONS or (body is None) != (weight_kg is None):
        raise ValueError
    if (zone is not None or level is not None) and operation not in EDIT:
        raise ValueError
    if (comfort_code is not None) != (operation in IMPORT):
        raise ValueError
    if reapply is not None and operation != "select_profile":
        raise ValueError
    if enabled is not None and operation not in ("select_profile", "onboarding_toggle"):
        raise ValueError
    if assigned is not None and operation != "save_main":
        raise ValueError
    if body is not None and weight_kg is not None:
        current = Comfort(
            Position(base_levels(body, weight_kg), posture or "back"), body != "undefined"
        )
    elif previous is not None:
        current = previous
    else:
        raise ValueError
    if operation == "onboarding_toggle":
        if enabled is None or any(
            value is not None for value in (body, posture, general, adjustments)
        ):
            raise ValueError
        writes: list[wire.Write] = []
        if enabled:
            # A profile unassignment may have zeroed the mattress slot. Apply
            # each new assignment before allowing the onboarding toggle.
            for key in wire.SLOTS:
                if key in current.positions and key not in current.assigned:
                    writes.append(wire.slot(key, current.positions[key].levels))
            current = replace(
                current, assigned=tuple(k for k in wire.SLOTS if k in current.positions)
            )
        current = replace(current, enabled=enabled and current.complete)
        return Plan(current, [*writes, wire.detection(current.enabled)])
    selected = current.selected
    if posture is not None:
        selected = current.positions.get(posture, replace(selected, posture=posture))
        current = replace(current, separate_position=False)
    if operation == "select_posture" and posture is None:
        raise ValueError
    if general is not None:
        selected = replace(selected, general=general)
    if adjustments is not None:
        selected = replace(selected, adjustments=tuple(adjustments))
    if comfort_code is not None:
        if not current.defined_body and operation == "preview_code":
            raise ValueError
        selected = selected.imported(comfort_code)
        current = replace(current, separate_position=selected.posture in current.positions)
    if operation in EDIT:
        if zone is None or level is None:
            raise ValueError
        selected = selected.edited(zone, level, onboarding=operation == "onboarding_edit")
    if operation in ("reset", "reset_zones"):
        selected = replace(
            selected,
            adjustments=ZERO,
            general=selected.general if operation == "reset_zones" else 0,
        )
    current = replace(current, selected=selected)
    targets = sweep(selected.levels)
    if operation == "preview_code":
        return Plan(previous, targets)
    if operation == "store_edit":
        assert zone is not None
        return Plan(current, [targets[zone - 1]])
    if operation not in SLOT_ACTIONS:
        return Plan(current, targets)

    if operation == "select_profile":
        current = replace(
            current,
            enabled=current.complete and (current.enabled if enabled is None else enabled),
            reapply=current.reapply if reapply is None else reapply,
        )
        if current.complete:
            targets.insert(0, wire.detection(current.enabled))
        return current.slot_plan(targets)

    key = selected.posture
    if key not in wire.SLOTS:
        raise ValueError
    positions = current.positions.copy()
    assignments = set(current.assigned)
    if operation == "generate":
        # An imported position can have the same posture (and even the same
        # levels) as a different, assigned position. Fill only missing slots.
        inherit = key in assignments and not current.separate_position
        for name in wire.SLOTS:
            if name not in positions:
                positions[name] = replace(selected, posture=name)
                if inherit:
                    assignments.add(name)
    elif (
        operation == "save_main"
        and key in assignments
        and (assigned is False or (assigned is None and current.separate_position))
    ):
        return Plan(replace(current, separate_position=True), targets)
    elif not (
        current.separate_position
        and key in assignments
        and operation in ("save_profile", "save_position")
    ):
        positions[key] = selected
        current = replace(current, separate_position=False)
    if operation in ("assign", "onboarding_assign") or assigned:
        assignments.add(key)
    elif operation in ("remove", "unassign", "onboarding_remove"):
        assignments.discard(key)
        if operation == "remove":
            del positions[key]
    current = replace(
        current, positions=positions, assigned=tuple(k for k in wire.SLOTS if k in assignments)
    )
    if operation == "save_main":
        return current.slot_plan(targets, key)
    if not current.complete:
        current = replace(current, enabled=False)
    if operation in ("onboarding_assign", "onboarding_remove"):
        # Onboarding always sends the calculated preset. A zero-level removal
        # also clears the mattress slot, so disable detection first.
        if operation == "onboarding_remove" and selected.levels == wire.EMPTY:
            return current.slot_plan([], key)
        writes = [wire.slot(key, selected.levels)]
        if not current.complete:
            writes.append(wire.detection(False))
        return Plan(current, writes)
    return current.slot_plan(targets if operation == "save_position" else [])
