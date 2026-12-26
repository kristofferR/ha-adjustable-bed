"""App-qualified fixed ASCII controls over Nordic UART."""

from __future__ import annotations

import gzip
import json
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from functools import cache
from pathlib import Path
from typing import Any, Final, NotRequired, TypedDict, cast

from ..const import BED_TYPE_MLILY_LEGACY, BED_TYPE_RMCONTROL_LEGACY, BED_TYPE_ZERO_G
from ..execution import NO_EXECUTION_CAPABILITIES, ExecutionCapabilities

_LEGACY_APP_NAMES: Final = {
    "sleep_evolution": "SleepEvolution",
    "wsilver_legacy": "W.Silver Products (3.x)",
}
APP_NAMES: Final = {
    **_LEGACY_APP_NAMES,
    BED_TYPE_ZERO_G: "ZERO G",
    BED_TYPE_MLILY_LEGACY: "MLILY 3.3.5",
    BED_TYPE_RMCONTROL_LEGACY: "RMControl 5",
}


class BranchData(TypedDict):
    writes: list[str]
    threshold: int | None


class ActionData(TypedDict):
    key: str
    label: str
    down: list[str]
    branches: dict[str, BranchData]
    states: list[str]
    short: list[str]
    short_guard: int | None
    release: list[str]
    select: str | None
    selected_value: int | None
    motion: bool
    down_by_selection: NotRequired[list[list[str]]]
    axis_value: NotRequired[int]
    reset_counter: NotRequired[bool]


class ScreenData(TypedDict):
    app: str
    code: str
    initial_ms: int
    period_ms: int
    routes: list[str]
    actions: list[ActionData]


@dataclass(frozen=True, slots=True)
class Branch:
    writes: tuple[str, ...]
    threshold: int | None


@dataclass(frozen=True, slots=True)
class Action:
    key: str
    label: str
    screen: str
    down: tuple[str, ...]
    branches: tuple[tuple[str, Branch], ...]
    states: tuple[str, ...]
    short: tuple[str, ...]
    short_guard: int | None
    release: tuple[str, ...]
    select: str | None
    selected_value: int | None
    motion: bool
    down_by_selection: tuple[tuple[str, ...], ...] = ()
    axis_value: int | None = None
    reset_counter: bool = False
    delayed_save: tuple[int, str] | None = None
    repositions: bool = False
    destructive: bool = False
    # The app does not say what the key does: the action can run it, no entity shows it.
    action_only: bool = False

    @property
    def programmable(self) -> bool:
        return self.delayed_save is not None or any(
            b.threshold is not None for _, b in self.branches
        )

    @property
    def choices(self) -> tuple[int, ...]:
        """Values of the app's axis/mode choice this control acts on, if any."""
        if self.select == "axis":
            return (0, 1)
        if self.select == "mode":
            # Mode 0 arms no movement.
            return tuple(m for m in (1, 2, 3) if m < len(self.states) and self.states[m] != "0")
        return ()

    def control_ids(self) -> tuple[str, ...]:
        """The bare key plus one "<key>@<choice>" id per choice."""
        return (self.key, *(f"{self.key}@{choice}" for choice in self.choices))


@dataclass(frozen=True, slots=True)
class RoutineStage:
    duration_ms: int
    marker_period_ms: int
    marker: str
    refresh: str
    release: str
    marker_limit: int | None


@dataclass(frozen=True, slots=True)
class LegacyProfile:
    key: str
    app: str
    code: str
    routes: tuple[str, ...]
    schedules: tuple[tuple[str, int, int], ...]
    actions: tuple[Action, ...]
    startup: tuple[str, ...] = ()
    routine: tuple[RoutineStage, ...] = ()
    single_tick_press: bool = False
    prefer_unacknowledged: bool = False
    stop_control: str | None = None
    # A save or reset needs confirmation, and a cancelled press never recalls.
    strict: bool = False
    # The setup choice, where the code alone does not tell two layouts apart.
    label: str = ""

    execution: ExecutionCapabilities = field(init=False)

    def __post_init__(self) -> None:
        controls = frozenset(c for a in self.actions if a.motion for c in a.control_ids())
        object.__setattr__(
            self,
            "execution",
            ExecutionCapabilities(hold="stream", hold_controls=controls)
            if controls
            else NO_EXECUTION_CAPABILITIES,
        )

    def action(self, key: str) -> Action:
        """The action for a control id, accepting "<key>@<choice>" for its offered choices."""
        base, _, choice = key.partition("@")
        for action in self.actions:
            if action.key == base and key in action.control_ids():
                return action
        raise ValueError("Choose a control offered by this app and prefix")


def _named(**labels: str) -> dict[str, dict[str, Any]]:
    return {key: {"label": label} for key, label in labels.items()}


def _pair(up: str, down: str, name: str) -> dict[str, dict[str, Any]]:
    return _named(**{up: f"{name} up", down: f"{name} down"})


# Keys of SleepEvolution and W.Silver 3.3.7 whose app command or name is wrong
# for the person pressing them. Each value is what the vendor's later apps show
# and send for the same remote.
_FIXES: Final[Mapping[str, Mapping[str, Mapping[str, Any]]]] = {
    # The app crossed these two keys: its head down picture sends foot up (26)
    # and its foot up picture head down (25). Each key keeps its command.
    "TH": {
        **_named(hddn="Head down", ftup="Foot up"),
        **_pair("syup", "sydn", "Head and foot"),
    },
    "ON": {
        **_named(hddn="Head down", ftup="Foot up"),
        # FLAT, and a letter P. Its 2E recalls memory 1 on other remotes.
        **_named(syup="Flat", sydn="Position P"),
    },
    # The pictures fill in the pillow, or tilt it.
    "M4": _pair("h26_mema", "h26_memb", "Pillow"),
    "T4": _pair("h26_mema", "h26_memb", "Pillow"),
    "BE": _pair("h26_lrup", "h26_lrdn", "Pillow"),
    "U5": _pair("neckinc", "neckdec", "Pillow"),
    "M3": _pair("h26_tiltup", "h26_tiltdn", "Head tilt"),
    "Mr": _pair("h26_tiltup", "h26_tiltdn", "Head tilt"),
    "Ms": _pair("h26_tiltup", "h26_tiltdn", "Head tilt"),
    # The app stores these under another key's slot.
    "A2": {"h26_tv": {"save": ","}, "h26_zg": {"save": "-"}},
    "U1": {"h26_zg": {"save": "f"}},
    "U2": {"h26_zg": {"save": "f"}},
    "Y2": {"iv_post8": {"save": "f"}},
    # The press kept the light code of the vendor's older key numbers, which is
    # head massage here. The app's own repeat timer has the right one.
    "TL": {"iv_post8": {"down": ("<",)}},
}


def _fixed(action: Action, change: Mapping[str, Any]) -> Action:
    change = dict(change)
    if (save := change.pop("save", None)) is not None:
        change["branches"] = tuple(
            (arm, replace(branch, writes=(save,))) for arm, branch in action.branches
        )
    return replace(action, **change)


def _corrected(profile: LegacyProfile) -> LegacyProfile:
    fixes = _FIXES.get(profile.code)
    if fixes is None:
        return profile
    return replace(
        profile,
        actions=tuple(_fixed(action, fixes.get(action.key, {})) for action in profile.actions),
    )


@cache
def profiles() -> dict[str, LegacyProfile]:
    from .richmat_ascii_apps import ascii_app_profiles
    from .zero_g import zero_g_profiles

    result = {key: _corrected(profile) for key, profile in app_profiles().items()}
    return result | zero_g_profiles() | ascii_app_profiles(result)


def app_profiles() -> dict[str, LegacyProfile]:
    """SleepEvolution and W.Silver 3.3.7 exactly as the apps send them."""
    data = cast(
        dict[str, ScreenData],
        json.loads(
            gzip.decompress((Path(__file__).parent / "data/richmat_legacy.json.gz").read_bytes())
        ),
    )
    result = {}
    for key, screen in data.items():
        actions = tuple(
            Action(
                key=a["key"],
                label=a["label"],
                screen=screen["code"],
                down=tuple(a["down"]),
                branches=tuple(
                    (k, Branch(tuple(v["writes"]), v["threshold"]))
                    for k, v in a["branches"].items()
                ),
                states=tuple(a["states"]),
                short=tuple(a["short"]),
                short_guard=a["short_guard"],
                release=tuple(a["release"]),
                select=a["select"],
                selected_value=a["selected_value"],
                motion=a["motion"],
                down_by_selection=tuple(tuple(v) for v in a.get("down_by_selection", [])),
                axis_value=a.get("axis_value"),
                reset_counter=a.get("reset_counter", False),
            )
            for a in screen["actions"]
        )
        result[key] = LegacyProfile(
            key,
            screen["app"],
            screen["code"],
            tuple(screen["routes"]),
            ((screen["code"], screen["initial_ms"], screen["period_ms"]),),
            actions,
            stop_control=next((a.key for a in actions if a.label.lower() == "stop"), None),
        )
    for app in _LEGACY_APP_NAMES:
        primary, massage = result[f"{app}:BE"], result.pop(f"{app}:BE_massage")
        result[primary.key] = replace(
            primary,
            schedules=primary.schedules + massage.schedules,
            actions=primary.actions
            + tuple(replace(a, key="massage_" + a.key) for a in massage.actions),
        )
    return result


def choices(app: str) -> dict[str, str]:
    return {p.code: p.label or p.code for p in profiles().values() if p.app == app}


def matching_profile(app: str, name: str | None) -> str:
    """Exact two-character case-sensitive source gates, only after app selection."""
    if name is None:
        return ""
    codes = [p.code for p in profiles().values() if p.app == app and name.startswith(p.routes)]
    # Two versions of an app can list one prefix with different commands: ask.
    return codes[0] if len(codes) == 1 else ""
