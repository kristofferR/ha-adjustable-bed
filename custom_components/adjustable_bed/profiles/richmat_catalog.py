"""Typed product data for apps driving the Richmat catalog controller."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

from ..codec.richmat import Record, record_20_len
from .richmat import RichmatProfile
from .richmat_app import Action, Product


@dataclass(frozen=True, slots=True)
class Runtime:
    code: str
    route: str
    remote_targets: tuple[str, ...]
    initial_release: bool
    query_order: tuple[str, ...]
    time_sync: bool
    sleep_query: bool
    initial_alarm: bool
    snore: bool


@dataclass(frozen=True, slots=True)
class BedRuntime:
    """App-owned rules for the direct-bed catalog route."""

    tick_ms: int
    program_ms: int
    light_delay_ms: int
    receive_expiry_s: float
    light_minutes: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class Catalog:
    key: str
    name: str
    wire: RichmatProfile
    actions: Mapping[str, Action]
    products: Mapping[str, Product]
    expansions: Mapping[str, tuple[str, ...]]
    bed: BedRuntime | None = None
    # Shared controls whose codes differ on one product, by product and action key.
    product_actions: Mapping[str, Mapping[str, Action]] = field(default_factory=dict)
    # Entity names by action key (``<key>_long`` for a long press). Without one
    # the app identifier is spelled out.
    labels: Mapping[str, str] = field(default_factory=dict)
    record: Record = record_20_len
    # Galaxy's reconciled runtime state differs from Good Vibe's accepted route.
    substitute_when_release: bool = False
    notification_menus: bool = False
    runtimes: Mapping[str, Runtime] = field(default_factory=dict)
    timer_codes: Mapping[str, Mapping[int, int]] = field(default_factory=dict)
    reply_gated_menus: bool = False
    release_initially: bool = True
    startup: tuple[tuple[str, int], ...] = (
        ("deviceFunctionItemExitLimit", 0),
        ("deviceFunctionItemCheckClock", 1),
        ("deviceFunctionItemCheckLight", 1),
    )
