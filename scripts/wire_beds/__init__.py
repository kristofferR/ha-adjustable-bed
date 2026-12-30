"""Capture-side models. Replay only consumes the resulting GATT event stream."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from functools import cache
from importlib import import_module
from pkgutil import iter_modules
from typing import Any, Protocol

Notify = Callable[[str, bytes], None]
ALL_PROPERTIES = ["read", "write", "write-without-response", "notify", "indicate"]


def gatt_properties(layout: dict[str, Any], uuid: str) -> list[str]:
    """Use the same exact, wildcard and default roles for the client and receiver."""
    properties = layout.get("properties", {})
    return properties.get(uuid, properties.get("*", ALL_PROPERTIES))


class ReadDenied(Exception):
    """A planned BLE read failure from the receiver."""


class Bed(Protocol):
    def respond(
        self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify,
    ) -> bytes:
        """Handle a GATT operation, returning the value for reads."""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        """Explain a known rejected probe. Leave new errors visible."""


@dataclass(frozen=True)
class Route:
    bed_type: str
    variant: str | None
    sid: str
    layout: dict[str, Any]
    entry_data: Mapping[str, Any]
    receiver_options: Mapping[str, Any] = field(default_factory=dict)

    def notification_target(self, service: str, uuid: str) -> str:
        """Identify the selected subscription even for replies to a different service."""
        if self.layout.get("service_scoped"):
            chars = self.layout["services"].values()
            if sum(group.count(uuid) for group in chars) > 1:
                return f"{service}/{uuid}"
        return uuid.lower()


@dataclass(frozen=True)
class FiniteProbe:
    """Interrupt a tap on a layout that cannot run a renewable hold."""

    move: dict[str, Any]
    expire_ms: int
    stop_ms: int
    mode: str = "finite_probe"
    cancel_only: bool = False  # No receiver STOP for an in-flight one-shot write.


@dataclass(frozen=True)
class Recipe:
    """Capture-only choices. All actions and device inputs end up in the file."""

    bed: Bed
    startup: tuple[str | dict[str, int], ...] = ()
    connect: tuple[str, ...] | None = None
    blocked_hold: bool = False
    scanner: dict[str, Any] | None = None
    variant: str | None = None
    observe_after_notify: tuple[str, ...] = ()
    observe_after: dict[str, tuple[str, ...]] = field(default_factory=dict)
    extra: dict[str, dict[str, Any]] = field(default_factory=dict)
    finite: FiniteProbe | None = None
    pulse_lease: bool = False  # Extend a pulsed cover to the scheduler ceiling.
    timed_lease: bool = False  # A cover tap is finite, but its native timed move can be leased.
    lease_up: bool = False  # Layouts that forbid synchronized downward movement.
    lease_control: str | None = None  # A named renewable action when the cover only taps.
    lease_motor: str | None = None  # Exercise a particular renewable cover.
    renew: tuple[int, int] | None = None  # duration and renewal offset, ms
    stop_ms: int | None = None  # Pick a STOP between refreshes for the normal lease.
    loss_after_ms: int | None = None
    lease_setup: dict[str, Any] | None = None  # Restore a selectable route before both holds.
    first_command: str | None = None  # Run a prerequisite such as room enrollment before other controls.
    omit_undeclared_prefixes: tuple[str, ...] = ()  # Omit synthetic probes for these control groups.


type Factory = Callable[[Route], Recipe | None]


@cache
def _factories(family: str | None = None) -> dict[str, list[Factory]]:
    """A public module builds its namesake bed type or its explicit BED_TYPES."""
    factories: dict[str, list[Factory]] = {}
    for item in iter_modules(__path__):
        if item.name.startswith("_") or (family is not None and item.name != family):
            continue
        module = import_module(f"{__name__}.{item.name}")
        for key in getattr(module, "BED_TYPES", (item.name,)):
            factories.setdefault(key, []).append(module.build)
    return factories


def create(
    bed_type: str, variant: str | None, sid: str, layout: dict[str, Any], entry_data: Mapping[str, Any],
    *, receiver_options: Mapping[str, Any] | None = None, family: str | None = None,
) -> Recipe | None:
    """Reject ambiguous ownership even if two modules support the same bed type."""
    route = Route(bed_type, variant, sid, layout, entry_data, receiver_options or {})
    matches = [recipe for build in _factories(family).get(bed_type, ()) if (recipe := build(route))]
    if len(matches) > 1:
        raise ValueError(f"multiple wire models for {sid}")
    if receiver_options and not matches:
        raise ValueError(f"receiver options without a model for {sid}")
    return matches[0] if matches else None
