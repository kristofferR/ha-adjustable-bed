"""Independent capture inputs. The replay client must not read this catalog.

Each family owns its scenarios and GATT layouts. Preserve the order of GATT
services, characteristics and scripted reply prefixes when editing them.
A scenario may borrow another layout in its file or one from _shared.json.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import Any

from scripts.wire_contract import read_json

INPUT_DIR = Path(__file__).resolve().parents[1] / "tests/fixtures/wire_inputs"


type StartupStep = str | dict[str, int]


@dataclass(frozen=True)
class Scenario:
    """One way to reach a controller: bed type plus the route that changes bytes."""

    id: str
    bed_type: str
    protocol_variant: str | None = None
    # Config-entry data merged over the common capture defaults.
    entry_data: dict[str, Any] = field(default_factory=dict)
    # Extra keyword arguments for ``create_controller``.
    factory_kwargs: dict[str, Any] = field(default_factory=dict)
    # Exact ValueError detail and evidence for a deliberate invalid selection.
    rejected_selection: dict[str, str] | None = None
    # A notify-capable layout that lacks the app's required acknowledged writer.
    rejected_writer: dict[str, str] | None = None
    # Scripted notifications, see ``FakeClient``.
    # ``before:<action>`` delivers a fresh report for an independent action.
    replies: dict[str, str] = field(default_factory=dict)
    stop_during_timed_move: bool = False
    # The stored GATT layout to use, when it is another scenario's.
    layout_id: str | None = None
    # Properties every characteristic advertises, overriding the stored layout.
    properties: tuple[str, ...] | None = None
    # A route can override only the writer on a layout with explicit GATT roles.
    property_target: str | None = None
    # BLE name of the primary receiver, when capturing a split editor.
    pair_primary: str | None = None
    # Pulse count and delay an entry saved, in place of the route's defaults.
    pulse: tuple[int, int] | None = None
    # During replay the file supplies the defaults as well as the scenario overrides.
    entry_defaults: dict[str, Any] | None = None
    advertisement_hex: str | None = None
    restored_state: dict[str, Any] | None = None
    startup: list[StartupStep] | None = None
    scanner: dict[str, Any] | None = None
    prepare_disconnect: bool = False
    environment: dict[str, Any] = field(default_factory=dict)
    cache_updates: bool = False
    cache_feedback: bool = False
    bcrypt_salt: str | None = None
    # Initial device conditions. Only the capture model sees these settings.
    receiver_options: dict[str, Any] = field(default_factory=dict)


@dataclass
class Inputs:
    scenarios: dict[str, Scenario] = field(default_factory=dict)
    layouts: dict[str, dict[str, Any]] = field(default_factory=dict)
    families: dict[str, list[str]] = field(default_factory=dict)


def decode_factory(options: dict[str, Any]) -> dict[str, Any]:
    """JSON encodes manufacturer IDs and bytes as decimal strings and hex."""
    kwargs = dict(options)
    if "manufacturer_data" in kwargs:
        kwargs["manufacturer_data"] = {
            int(k): bytes.fromhex(v) for k, v in kwargs["manufacturer_data"].items()
        }
    return kwargs


def _scenario(sid: str, data: dict[str, Any]) -> Scenario:
    if "entry_defaults" in data:
        raise ValueError(f"{sid}: entry defaults are reserved for replay")
    for key in ("properties", "pulse"):
        if key in data:
            data[key] = tuple(data[key])
    if "factory_kwargs" in data:
        data["factory_kwargs"] = decode_factory(data["factory_kwargs"])
    return Scenario(sid, **data)


def load_inputs(family: str | None = None, *, root: Path = INPUT_DIR) -> Inputs:
    """Load exactly the selected family, or the complete catalog with collision checks."""
    if family and (not family.isidentifier() or family == "_shared"):
        raise ValueError(f"invalid input family: {family}")
    shared = read_json(root / "_shared.json")["layouts"]
    result = Inputs(layouts=shared.copy())
    files = [root / f"{family}.json"] if family else sorted(root.glob("*.json"))
    for path in files:
        if path.stem == "_shared":
            continue
        data = read_json(path)
        cases = data.get("scenarios", {})
        local = data.get("layouts", {})
        if not cases or data.keys() - {"scenarios", "layouts"}:
            raise ValueError(f"missing scenarios or unknown fields in {path}")
        if repeated := cases.keys() & result.scenarios.keys():
            raise ValueError(f"duplicate scenarios in {path}: {sorted(repeated)}")
        if repeated := local.keys() & result.layouts.keys():
            raise ValueError(f"duplicate layouts in {path}: {sorted(repeated)}")
        result.layouts.update(local)
        result.families[path.stem] = sorted(cases)
        for sid, fields in cases.items():
            scenario = _scenario(sid, fields)
            key = scenario.layout_id or sid
            if key not in local and key not in shared:
                raise ValueError(f"{path}: scenario {sid!r} has no local or shared layout {key!r}")
            result.scenarios[sid] = scenario
    return result


def build_scenarios() -> list[Scenario]:
    return list(load_inputs().scenarios.values())


@cache
def _catalog() -> Inputs:
    return load_inputs()


def effective_layout(scenario: Scenario, layout: dict[str, Any]) -> dict[str, Any]:
    """Apply the route's advertised properties without changing a shared layout."""
    if scenario.properties is None:
        return layout
    props = dict(layout.get("properties", {}))
    if scenario.property_target is None:
        props["*"] = list(scenario.properties)
    else:
        if scenario.property_target not in props:
            raise ValueError(f"{scenario.id}: unknown write property target")
        modes = {"write", "write-without-response"}
        props[scenario.property_target] = [
            *(key for key in props[scenario.property_target] if key not in modes),
            *(key for key in scenario.properties if key in modes),
        ]
    return {**layout, "properties": props}


def case(sid: str) -> tuple[Scenario, dict[str, Any]]:
    """Give test helpers their own mutable inputs without reloading every family."""
    inputs = _catalog()
    scenario = inputs.scenarios[sid]
    layout = effective_layout(scenario, inputs.layouts[scenario.layout_id or sid])
    return deepcopy((scenario, layout))


def layouts() -> dict[str, dict[str, Any]]:
    return deepcopy(_catalog().layouts)
