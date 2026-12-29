"""SUTA Smart Home panel selection and command schedules for both app profiles."""

from __future__ import annotations

import gzip
import json
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Final, Literal, cast, get_args

from .. import catalog_json
from ..const import SUTA_VARIANT_32337
from ..execution import NO_EXECUTION_CAPABILITIES, ExecutionCapabilities

Kind = Literal["tap", "motion", "save", "dt", "lv", "fan", "stop", "clock", "light"]


@dataclass(frozen=True, slots=True)
class Command:
    text: str
    kind: Kind
    count: int
    delay_ms: int
    interval_ms: int
    suffixes: tuple[str, ...]
    source_scope: str


@dataclass(frozen=True, slots=True)
class SutaProfile:
    key: str
    commands: dict[str, Command]
    threshold_s: int
    refresh_ms: int
    layout: str | None
    stop_click: tuple[Command, ...] = ()

    execution: ExecutionCapabilities = field(default=NO_EXECUTION_CAPABILITIES, init=False)

    def __post_init__(self) -> None:
        # Only motor refreshes may be renewed; countdowns remain finite.
        controls = frozenset(k for k, c in self.commands.items() if c.kind == "motion")
        if controls:
            object.__setattr__(self, "execution", ExecutionCapabilities(hold="stream", hold_controls=controls))


@dataclass(frozen=True, slots=True)
class BinaryAction:
    key: str
    label: str
    controllers: tuple[str, ...]
    prefixes: tuple[bytes, ...]


with gzip.open(Path(__file__).parent.parent / "beds/suta/catalog.json.gz", "rt") as _file:
    _catalog = json.load(_file)


def _commands(rows: dict) -> dict[str, Command]:
    return {
        key: Command(row["text"], row["kind"], row["count"], row["delay_ms"],
                     row["interval_ms"], tuple(row["suffixes"]), row["source_scope"])
        for key, row in rows.items()
    }


PROFILES: Final = {
    key: SutaProfile(key, _commands(row["commands"]), row["threshold_s"], row["refresh_ms"], row["layout"])
    for key, row in _catalog["profiles"].items()
}
def _current_command(node: catalog_json.Node) -> Command:
    row = node.record("text", "kind", "count", "delay_ms", "interval_ms", "suffixes", "source_scope")
    kind = row["kind"].text()
    if kind not in get_args(Kind):
        row["kind"].fail("a SUTA command kind")
    return Command(
        row["text"].text(), cast(Kind, kind), row["count"].integer(),
        row["delay_ms"].integer(), row["interval_ms"].integer(),
        tuple(value.text() for value in row["suffixes"].items()), row["source_scope"].text(),
    )


def _current_profile(key: str, node: catalog_json.Node) -> SutaProfile:
    row = node.record("commands", "threshold_s", "refresh_ms", "layout", "stop_click")
    return SutaProfile(
        key, {action: _current_command(command) for action, command in row["commands"].entries().items()},
        row["threshold_s"].integer(), row["refresh_ms"].integer(), row["layout"].optional_text(),
        tuple(Command(text.text(), "stop", count.integer(), delay.integer(), interval.integer(), (), "Stop button")
              for text, count, delay, interval in (frame.row(4) for frame in row["stop_click"].items())),
    )


_current = catalog_json.load(Path(__file__).parent.parent / "beds/suta", "catalog_32337").record(
    "profiles", "routes",
)
CURRENT_PROFILES: Final = {
    key: _current_profile(key, profile) for key, profile in _current["profiles"].entries().items()
}
CURRENT_ROUTES: Final = {
    mode: {key: panel.optional_text() for key, panel in routes.entries().items()}
    for mode, routes in _current["routes"].record("single", "pair").items()
}
SNORE_EFFECT: Final = Command("AT+MODE=BOTH SNORE", "tap", 3, 100, 100, (), "VM event")
FLAT_EFFECT: Final = Command("AT+MODE=BOTH FLAT", "tap", 3, 100, 100, (), "VM event")
SHORT_NAME: Final = SutaProfile("short-name", {}, 0, 0, None)
SHARED: Final = _commands(_catalog["shared"])
CURRENT_SHARED: Final = {
    "set_date": Command("AT+SD=", "clock", 3, 200, 200, (), "Clock calibration"),
    "get_date": Command("AT+GD", "tap", 3, 200, 200, (), "Clock calibration"),
    "get_alarm": Command("AT+GA", "tap", 3, 200, 200, (), "Alarm list"),
    "get_sys_version": Command("AT+GETSYSTEM=VERSION", "tap", 1, 0, 0, (), "Device information"),
}
ROUTES: Final[dict[str, str | None]] = {row["id"]: row["controller"] for row in _catalog["routes"]}
BINARY: Final = {
    row["label"].replace(" ", "_"): BinaryAction(
        row["label"].replace(" ", "_"), row["label"], tuple(row["controller"].split("/")),
        tuple(bytes.fromhex(p) for p in row["prefixes"]),
    )
    for row in _catalog["binary"]
}
FFE0: Final = "0000ffe0-0000-1000-8000-00805f9b34fb"
FFF0: Final = "0000fff0-0000-1000-8000-00805f9b34fb"
_FFE_NAMES: Final = ("MOON", "TEMP", "RBHC", "DRAWER", "STORAGE", "SOFA", "YOGABED", "ROLLSOFA")
YOGA_BED_NAME_PREFIX: Final = "SUTA-YOGABED"
YOGA_BED_PRESETS: Final = {
    key: Command(f"AT+MODE=BOTH {mode}", "tap", 1, 0, 0, (), "T")
    for key, mode in (
        ("mode_swing", "SWING"),
        ("mode_chair", "CHAIR"),
        ("mode_both_yoga", "YOGA"),
        ("mode_both_pull", "PULL"),
    )
}
_YOGA_PANEL: Final = CURRENT_PROFILES["YogoControllerFragment"]
YOGA_BED_PROFILE: Final = replace(_YOGA_PANEL, commands={**_YOGA_PANEL.commands, **YOGA_BED_PRESETS})


def service_for_name(name: str, variant: str | None = None) -> str:
    prefixes = _FFE_NAMES + ("CHILD", "YogaChair") if variant == SUTA_VARIANT_32337 else _FFE_NAMES
    return FFE0 if any(name.startswith("SUTA-" + suffix) for suffix in prefixes) else FFF0


def route_for_name(name: str) -> str:
    """Keep the disjoint nine-character UI partition, including its exits."""
    if len(name) < 9:
        return "short-name"
    prefix = name[:9]
    if prefix == "SUTA-M510":
        return "SUTA-M510D*" if name.startswith("SUTA-M510D") else "SUTA-M510* except D"
    if prefix == "SUTA-B202":
        return "SUTA-B202D*" if name.startswith("SUTA-B202D") else "SUTA-B202* except D"
    if prefix == "SUTA-B206":
        for suffix in ("A", "H"):
            if name.startswith("SUTA-B206" + suffix):
                return "SUTA-B206" + suffix + "*"
        return "SUTA-B206* except A,H"
    candidate = prefix + "*"
    return candidate if candidate in ROUTES else "fallback"


def current_route(name: str, *, paired: bool = False) -> str:
    """Resolve the case-sensitive full-name exceptions before the panel prefix."""
    if len(name) < 9:
        return "~short"
    prefix = name[:9]
    if paired:
        exceptions = ("SUTA-B201A", "SUTA-B804A", "SUTA-M410C")
    else:
        if name in ("SUTA-B201B", "SUTA-J300_DC"):
            return name
        exceptions = ("SUTA-B202D", "SUTA-B206A", "SUTA-B206E", "SUTA-B206H",
                      "SUTA-M510C", "SUTA-M510D", "SUTA-M510E", "SUTA-M510F")
    for exception in exceptions:
        if name.startswith(exception):
            return exception
    return prefix if prefix in CURRENT_ROUTES["pair" if paired else "single"] else "~fallback"


def can_start_pair(name: str) -> bool:
    return name != "SUTA-J300_DC" and name.startswith((
        "SUTA-U600", "SUTA-J300", "SUTA-300i", "SUTA-B201A", "SUTA-B804A",
        "SUTA-200i", "SUTA-400i", "SUTA-P200", "SUTA-P210", "SUTA-M410C",
    ))


def can_use_pair_side(name: str) -> bool:
    return len(name) >= 9 and name.startswith("SUTA-") and not name.startswith("SUTA-DRAW")


def profile_for_name(name: str, variant: str | None = None, *, paired: bool = False) -> SutaProfile | None:
    if variant == SUTA_VARIANT_32337:
        key = CURRENT_ROUTES["pair" if paired else "single"][current_route(name, paired=paired)]
        if key == _YOGA_PANEL.key and name.startswith(YOGA_BED_NAME_PREFIX):
            return YOGA_BED_PROFILE
        return CURRENT_PROFILES[key] if key else None
    key = ROUTES[route_for_name(name)]
    return PROFILES[key] if key else None
